"""
Blink Embedded Apple-Style Web Server & Localhost Preview.
Serves the 1:1 Apple glassmorphic UI, live MJPEG whole-sensor camera feed,
and REST configuration endpoints using pure Python standard library.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import threading
import time
import uuid
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional, Dict, Any, List

try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except ImportError:
    cv2 = None
    np = None
    HAS_CV2 = False

from blink.core.config import BlinkSettings
from blink.core.crypto import SecureCredentialManager, SecureFaceStore
from blink.core.paths import get_resources_dir, get_resource_path
from blink.system.platform_info import IS_WINDOWS

if HAS_CV2:
    try:
        from blink.vision.camera import CameraManager
        from blink.vision.detector import FaceDetector, DetectedFace
        from blink.vision.aligner import FaceAligner
        from blink.vision.embedder import ArcFaceEmbedder
    except Exception:
        CameraManager = None
        FaceDetector = None
        FaceAligner = None
        ArcFaceEmbedder = None
else:
    CameraManager = None
    FaceDetector = None
    FaceAligner = None
    ArcFaceEmbedder = None

def get_web_dir() -> Path:
    """Universally resolves the web UI static files directory across dev and PyInstaller."""
    candidates: List[Path] = []
    if hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        candidates.append(meipass / "blink" / "ui" / "web")
        candidates.append(meipass / "ui" / "web")
        candidates.append(meipass / "web")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "blink" / "ui" / "web")
        candidates.append(exe_dir / "_internal" / "blink" / "ui" / "web")
        candidates.append(exe_dir / "_internal" / "ui" / "web")
        candidates.append(exe_dir / "ui" / "web")
        candidates.append(exe_dir / "web")
    this_file = Path(__file__).resolve()
    candidates.append(this_file.parent / "web")
    candidates.append(this_file.parent.parent / "ui" / "web")
    for cand in candidates:
        try:
            if cand.is_dir() and (cand / "index.html").is_file():
                return cand
        except Exception:
            continue
    return this_file.parent / "web"

WEB_DIR = get_web_dir()
RESOURCES_DIR = get_resources_dir()

# Global shared camera and vision pipeline
_camera_mgr: Optional[CameraManager] = None
_face_detector: Optional[FaceDetector] = None
_face_aligner: Optional[FaceAligner] = None
_face_embedder: Optional[ArcFaceEmbedder] = None
_server_instance: Optional[ThreadingHTTPServer] = None
_server_thread: Optional[threading.Thread] = None

_latest_telemetry: Dict[str, Any] = {
    "latency_ms": 14.5,
    "fps": 60,
    "liveness_status": "PASS",
    "liveness_score": 0.95,
    "pose": {"yaw": 0.0, "pitch": 0.0, "roll": 0.0},
}


def _get_camera() -> CameraManager:
    global _camera_mgr
    if _camera_mgr is None:
        settings = BlinkSettings.load()
        _camera_mgr = CameraManager(device_index=settings.camera_index)
        _camera_mgr.start()
    return _camera_mgr


def _get_detector() -> FaceDetector:
    global _face_detector
    if _face_detector is None:
        _face_detector = FaceDetector()
    return _face_detector


def _get_aligner() -> FaceAligner:
    global _face_aligner
    if _face_aligner is None:
        _face_aligner = FaceAligner()
    return _face_aligner


def _get_embedder() -> ArcFaceEmbedder:
    global _face_embedder
    if _face_embedder is None:
        _face_embedder = ArcFaceEmbedder()
    return _face_embedder


class BlinkWebRequestHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Suppress verbose HTTP access logs in console
        pass

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url_path = self.path.split("?")[0]

        # 1. API Endpoints
        if url_path == "/api/status":
            self._handle_api_status()
            return
        elif url_path == "/api/telemetry":
            self._handle_api_telemetry()
            return
        elif url_path == "/api/camera/stream":
            self._handle_camera_stream()
            return

        # 2. Static Resources (Videos / Logos)
        if url_path in ("/logo.png", "/final.png", "/appicon.png"):
            logo_path = get_resource_path("final.png")
            self._serve_file(logo_path, "image/png")
            return
        elif url_path.endswith(".mp4"):
            fname = Path(url_path).name
            vid_path = get_resource_path(fname)
            self._serve_file(vid_path, "video/mp4")
            return

        # 3. Web UI Static Files
        if url_path in ("/", "/index.html"):
            self._serve_file(WEB_DIR / "index.html", "text/html")
        elif url_path == "/style.css":
            self._serve_file(WEB_DIR / "style.css", "text/css")
        elif url_path == "/app.js":
            self._serve_file(WEB_DIR / "app.js", "application/javascript")
        else:
            local_file = WEB_DIR / url_path.lstrip("/")
            if local_file.is_file():
                mime, _ = mimetypes.guess_type(str(local_file))
                self._serve_file(local_file, mime or "application/octet-stream")
            else:
                self.send_error(404, "File Not Found")

    def do_POST(self):
        url_path = self.path.split("?")[0]
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else "{}"
        try:
            data = json.loads(body)
        except Exception:
            data = {}

        if url_path == "/api/settings":
            settings = BlinkSettings.load()
            for k, v in data.items():
                if hasattr(settings, k):
                    setattr(settings, k, v)
            settings.save()
            self._send_json({"ok": True, "settings": settings.__dict__})

        elif url_path == "/api/password":
            pwd = data.get("password", "")
            if pwd:
                SecureCredentialManager.save_password(pwd)
                self._send_json({"ok": True})
            else:
                self._send_json({"ok": False, "error": "Empty password"})

        elif url_path == "/api/enroll/save":
            name = data.get("name", "My Face")
            cam = _get_camera()
            latest = cam.get_latest_frame()
            frame = latest[1] if latest is not None else None
            if frame is not None:
                detector = _get_detector()
                aligner = _get_aligner()
                embedder = _get_embedder()
                faces = detector.detect_faces_fast(frame, max_dim=480, compute_106_landmarks=False)
                if faces:
                    dominant = FaceDetector.select_dominant_face(faces, frame_width=frame.shape[1])
                    target_face = dominant if dominant is not None else faces[0]
                    aligned = aligner.align(target_face, frame)
                    if aligned is not None:
                        emb = embedder.compute_embedding(aligned, flip_augment=True)
                        sample = {"embedding": emb.tolist(), "pose": "center", "captured_at": time.time(), "quality": float(target_face.score)}
                        identities = SecureFaceStore.load_identities()
                        new_id = {
                            "id": str(uuid.uuid4()),
                            "name": name,
                            "samples": [sample],
                            "model_identifier": "arcface-w600k_mbf-v1",
                            "embedding_dimension": 512,
                            "created_at": time.time(),
                            "is_enabled": True,
                        }
                        identities.append(new_id)
                        SecureFaceStore.save_identities(identities)
                        settings = BlinkSettings.load()
                        settings.is_face_unlock_enabled = True
                        settings.save()
                        self._send_json({"ok": True, "identity": new_id})
                        return
            self._send_json({"ok": False, "error": "No face detected in sensor frame"})

        elif url_path == "/api/identities/delete":
            ident_id = str(data.get("id", ""))
            identities = SecureFaceStore.load_identities()
            updated = [i for i in identities if str(i.get("id")) != ident_id]
            SecureFaceStore.save_identities(updated)
            self._send_json({"ok": True, "count": len(updated)})

        else:
            self.send_error(404, "Endpoint Not Found")

    def _serve_file(self, path: Path, mime_type: str):
        if not path.is_file():
            self.send_error(404, f"File {path.name} not found")
            return
        try:
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        except Exception as e:
            self.send_error(500, str(e))

    def _send_json(self, payload: Any):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _handle_api_status(self):
        settings = BlinkSettings.load()
        identities = SecureFaceStore.load_identities()
        resp = {
            "is_face_unlock_enabled": settings.is_face_unlock_enabled,
            "match_threshold": settings.match_threshold,
            "face_detection_seconds": settings.face_detection_seconds,
            "liveness_mode": settings.liveness_mode,
            "has_password": SecureCredentialManager.has_stored_password(),
            "identities": identities,
        }
        self._send_json(resp)

    def _handle_api_telemetry(self):
        global _latest_telemetry
        self._send_json(_latest_telemetry)

    def _handle_camera_stream(self):
        """Streams real-time MJPEG camera frames with 106-point HUD overlays."""
        if not HAS_CV2 or CameraManager is None or FaceDetector is None:
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.end_headers()
            self.wfile.write(b'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="100%" height="100%" fill="#0a0a0c"/><text x="50%" y="50%" fill="#8e8e93" font-family="-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif" font-size="16" text-anchor="middle">Camera Sensor Feed (Simulator Mode)</text></svg>')
            return

        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        cam = _get_camera()
        detector = _get_detector()

        while True:
            try:
                latest = cam.get_latest_frame()
                if latest is None:
                    time.sleep(0.03)
                    continue
                _, frame = latest

                t0 = time.time()
                faces = detector.detect_faces_fast(frame, max_dim=480, compute_106_landmarks=True)
                t_latency = (time.time() - t0) * 1000.0

                display_frame = frame.copy()

                if faces:
                    f = faces[0]
                    # Update global telemetry
                    _latest_telemetry["latency_ms"] = t_latency
                    _latest_telemetry["pose"] = {
                        "yaw": float(np.degrees(f.yaw)),
                        "pitch": float(np.degrees(f.pitch)),
                        "roll": float(np.degrees(f.roll)),
                    }

                    # Draw neon Face Box with rounded corners
                    x, y, w, h = f.bbox
                    cv2.rectangle(display_frame, (x, y), (x + w, y + h), (52, 199, 89), 2)

                    # Draw 5-point alignment landmarks
                    if f.landmarks_5pt is not None:
                        for pt in f.landmarks_5pt:
                            cv2.circle(display_frame, (int(pt[0]), int(pt[1])), 4, (0, 113, 227), -1)

                    # Draw 106-point landmark dots
                    if f.landmarks_106pt is not None:
                        for pt in f.landmarks_106pt:
                            cv2.circle(display_frame, (int(pt[0]), int(pt[1])), 1, (255, 255, 255), -1)

                # JPEG compression
                ret, jpeg = cv2.imencode(".jpg", display_frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if not ret:
                    continue

                self.wfile.write(b"--frame\r\n")
                self.wfile.write(b"Content-Type: image/jpeg\r\n\r\n")
                self.wfile.write(jpeg.tobytes())
                self.wfile.write(b"\r\n")

                time.sleep(0.033)  # ~30 FPS
            except (BrokenPipeError, ConnectionResetError):
                break
            except Exception:
                time.sleep(0.05)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def run_web_server(port: int = 5050, open_browser: bool = True):
    """Starts the Blink local preview web server on http://127.0.0.1:port."""
    server_address = ("127.0.0.1", port)
    httpd = ReusableThreadingHTTPServer(server_address, BlinkWebRequestHandler)
    print(f"\n============================================================")
    print(f"      BLINK BIOMETRIC UI RUNNING AT http://localhost:{port}")
    print(f"      Also accessible at http://127.0.0.1:{port}")
    print(f"============================================================\n")

    if open_browser:
        # Launch dedicated browser window
        url = f"http://127.0.0.1:{port}"
        # On Windows, try launching msedge in app mode for a frameless native window
        if IS_WINDOWS:
            edge_launched = False
            edge_candidates = [
                os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
                os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
                os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
                "msedge.exe",
            ]
            for edge_bin in edge_candidates:
                try:
                    import subprocess
                    if os.path.isfile(edge_bin) or edge_bin == "msedge.exe":
                        subprocess.Popen([edge_bin, f"--app={url}"])
                        edge_launched = True
                        break
                except Exception:
                    continue
            if not edge_launched:
                webbrowser.open(url)
        else:
            # On Linux, try Chrome/Chromium --app mode, fallback to default browser
            opened = False
            for browser_cmd in ["google-chrome", "chromium-browser", "chromium", "brave-browser"]:
                try:
                    import subprocess
                    subprocess.Popen([browser_cmd, f"--app={url}"])
                    opened = True
                    break
                except Exception:
                    continue
            if not opened:
                webbrowser.open(url)

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("[Web] Server stopped.")
        httpd.server_close()


def start_server_background(port: int = 5050):
    global _server_instance, _server_thread
    if _server_instance is not None:
        return
    _server_instance = ReusableThreadingHTTPServer(("127.0.0.1", port), BlinkWebRequestHandler)
    _server_thread = threading.Thread(target=_server_instance.serve_forever, daemon=True, name="BlinkWebServerThread")
    _server_thread.start()
    print(f"[Web] Background server running on http://127.0.0.1:{port} and http://localhost:{port}")


if __name__ == "__main__":
    run_web_server(port=5050, open_browser=True)
