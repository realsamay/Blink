# Blink-Faceunlock

<p align="center">
  <img src="blink/resources/final.png" alt="Blink-Faceunlock Face ID Logo" width="128" />
  <br>
  <strong>On-Device Face ID, Biometric Screen Unlock, App Lock, and Encrypted Vault for Linux &amp; Windows</strong>
  <br>
  <em>A fast, private, 100% offline Windows Hello and Howdy alternative powered by YuNet CNN and ArcFace 512-D embeddings.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Platforms-Linux%20%7C%20Windows-0078D6?style=flat" alt="Supported Platforms: Linux and Windows" />
  <img src="https://img.shields.io/badge/Privacy-100%25%20Offline-30D158?style=flat" alt="100% Offline Biometrics" />
  <img src="https://img.shields.io/badge/Encryption-AES--256--GCM-1C1C1E?style=flat" alt="AES-256-GCM Encryption" />
  <img src="https://img.shields.io/badge/Release-v2.2.13-0A84FF?style=flat" alt="Latest Release v2.2.13" />
  <img src="https://img.shields.io/badge/License-GPLv3-0568FD?style=flat" alt="License GPL-3.0" />
</p>

<p align="center">
  <a href="https://blink-faceunlock.vercel.app">
    <img src="https://img.shields.io/badge/Official%20Website-blink--faceunlock.vercel.app-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Official Blink Face Unlock Website" />
  </a>
  &nbsp;
  <a href="https://github.com/realsamay/Blink-Faceunlock/releases/download/v2.2.13/blink_2.2.13_amd64.deb">
    <img src="https://img.shields.io/badge/Download%20.deb-Linux%20x64-E95420?style=for-the-badge&logo=ubuntu&logoColor=white" alt="Download .deb for Linux" />
  </a>
  &nbsp;
  <a href="https://github.com/realsamay/Blink-Faceunlock/releases/download/v2.2.13/Blink-Setup-x64.exe">
    <img src="https://img.shields.io/badge/Download%20.exe-Windows%2010%2F11-0078D6?style=for-the-badge&logo=windows&logoColor=white" alt="Download .exe for Windows" />
  </a>
</p>

<p align="center">
  <img src="docs/screenshots/Blink-Lockscreen-Preview.gif" alt="Blink Face Unlock animated lockscreen preview showing the floating obsidian Dynamic Island Face ID pill scanning and unlocking a laptop desktop offline" width="520" />
  <br>
  <sub><strong>Lockscreen Face ID in action</strong> — Wake your laptop and Blink's Dynamic Island pill verifies your face locally and unlocks your desktop cleanly.</sub>
</p>

---

## What is Blink?

**Blink** is a native, offline facial recognition unlock and biometric security suite for **Linux** (Linux Mint, Ubuntu, Lubuntu, Debian, Kali Linux, Pop!\_OS, Fedora, Arch) and **Windows 10/11**. It unlocks your lockscreen automatically on wake, lid open, user activity, or Windows (`Super`) key press, and protects individual applications, folders, and files behind **Face ID verification** and **AES-256-GCM encryption** via **Blink Lock**.

All neural inference runs locally on standard CPU hardware using **YuNet** face detection and **ArcFace MobileFaceNet** (`w600k_mbf.onnx`) 512-dimensional embeddings. No biometric data, camera frames, or credentials ever leave your device.

**Official Links:** [Blink Face Unlock Website](https://blink-faceunlock.vercel.app) • [Downloads (v2.2.13)](https://blink-faceunlock.vercel.app/download) • [Architecture &amp; About](https://blink-faceunlock.vercel.app/about) • [Community &amp; Support](https://blink-faceunlock.vercel.app/connect)

---

## Showcase & Interface Previews

<p align="center">
  <img src="docs/screenshots/Blink-Home-Preview.png" alt="Blink Face ID and Password settings interface displaying an active face profile at 80 percent match with three enrolled poses and Linux lockscreen wake trigger toggles" width="800" />
  <br>
  <sub><strong>Blink Settings (Face ID &amp; Password)</strong> — Live profile recognition status, multi-pose management, and granular lockscreen wake triggers.</sub>
</p>

<table>
  <tr>
    <th align="center">Multi-Pose Face Enrollment</th>
    <th align="center">Real-Time Neural HUD &amp; Liveness Diagnostics</th>
  </tr>
  <tr>
    <td align="center" width="38%">
      <img src="docs/screenshots/facialdatasavingpreview.png" alt="Blink Multi-Pose Face ID enrollment completion screen showing a 100 percent green radial capture ring and local profile naming" width="260" />
      <br>
      <sub>Guided 360-degree radial capture ring saves encrypted local face embeddings on-device.</sub>
    </td>
    <td align="center" width="62%">
      <img src="docs/screenshots/Blink-Preview-Diagnostics.png" alt="Blink Diagnostics dashboard showing NEURAL HUD 5-point YuNet landmarks, 84 percent cosine similarity match, depth pose score 1.00, and confirmed liveness verdict" width="540" />
      <br>
      <sub>Live telemetry inspects YuNet landmarks, cosine match score, 3D depth/pose, glare checks, and liveness confirmation.</sub>
    </td>
  </tr>
</table>

---

## Key Features

### Biometric Screen Unlock
- **100% On-Device Neural Pipeline**: Combines YuNet CNN face detection, 5-point canonical affine alignment (`112×112`), and 512-D ArcFace cosine similarity matching on CPU with zero cloud calls.
- **Multi-Face & 60 FPS Enrollment**: Supports multiple enrolled face profiles with a guided multi-pose enrollment wizard running at 60 FPS on downscaled frames.
- **Instant Credential Injection**: Uses a persistent, pre-warmed Linux kernel `/dev/uinput` virtual keyboard (`< 25 ms`) and Win32 `SendInput` (`< 5 ms`, layout-independent `KEYEVENTF_UNICODE`) on Windows.
- **Smart Lockscreen Triggers**: Arms automatically on lock, display wake, idle-return via `libXss` / `WTSRegisterSessionNotification`, or on demand by pressing the **Windows (`Super`) key** on Linux (or `Enter` on Windows).
- **Works with Any Camera**: Compatible with integrated laptop webcams, external USB cameras, and infrared (IR) sensors.

### Dynamic Island Biometric Overlay
- **Hardware-Masked Floating Card**: Renders a `148 × 148 px` (`28 px` corner radius) obsidian squircle under the camera notch with a centered `116 × 116 px` (`20 px` radius) 60 FPS animation surface clipped at the X11 server level via `XShape`.
- **Seamless In-Place Password Morph**: When Face ID cannot detect a face during Blink Lock verification on Linux, the pill smoothly morphs at 60 FPS into a `200 × 180 px` (`35 px` radius) password entry card with immediate X11 keyboard focus, spring error shake, and click-to-retry padlock.

### Blink Lock (App, Folder, and File Vault)
- **Biometric App Lock**: Intercepts protected desktop applications upon window focus, minimizes them for privacy, verifies identity, and restores the unlocked window upfront over active windows. Supports Snap, Flatpak, Electron, and native apps via `WM_CLASS` and `/proc/<pid>/comm` matching.
- **In-Place Encrypted Folders & Files**: Encrypts folders and files in place using **AES-256-GCM** (`BLINKLOCK` container format). Locked folders retain their directory path, display red folder styling and lock emblems on Linux, and launch biometric unlock in place.
- **File Manager & Drag-and-Drop Integration**: Native right-click actions (`Lock with Blink`, `Unlock with Blink`, `Lock App with Blink`) for Nemo, Nautilus, Caja, and Windows Explorer, plus drag-and-drop vault locking in Blink Settings.
- **Smart Session & Re-Lock Controls**: Includes configurable unlock grace periods (`Immediate` to `15 minutes`), automatic app session revocation on screen lock, 1-click **Quick Re-Lock** history for recently unlocked files/folders, optional **Auto Re-Lock on Screen Lock**, and an instant **Panic Lock** button.

### Security & Anti-Spoofing
- **5-Cue Liveness Analyzer**: Evaluates screen glare specular reflections, rectangular device bezel edges, 3D planar homography residuals, nose depth parallax, and eye-blink dynamics to block photo and video replay spoofs.
- **Hardware-Bound Key Derivation**: Derives encryption keys with PBKDF2-HMAC-SHA256 (`100,000` iterations) bound to `/etc/machine-id` (Linux) or `MachineGuid` (Windows) plus local salt, zeroing plaintext password buffers immediately after injection.
- **Built-In Self-Updater**: Queries GitHub Releases inside **Settings -> About** (or `blink check-update` / `blink update`) with changelog previews and one-click upgrades via `pkexec` on Linux or the Windows update helper.

---

## Comparison: Blink vs. Howdy vs. Windows Hello

| Feature | Blink (v2.2.13) | Howdy | Windows Hello |
| :--- | :--- | :--- | :--- |
| **Linux Support** | Cinnamon, GNOME, KDE, XFCE, MATE | PAM-based distros | Not supported |
| **Windows 10/11 Support** | Native Win32 overlay & `SendInput` | Not supported | Native OS |
| **Works on Standard RGB Webcams** | Yes (plus IR sensors) | Best with IR (limited RGB anti-spoof) | Requires certified IR/TPM camera |
| **App, Folder & File AES-256 Lock** | Built-in (`Blink Lock`) | No | No |
| **Morphing Dynamic Notch UI** | Yes (`148×148` to `200×180` card) | No | System banner only |
| **In-App Self-Updater** | Yes (`.deb` and `.exe`) | Manual `apt` / `git` | Windows Update |
| **5-Cue Anti-Spoofing Liveness** | Yes (RGB + geometry cues) | Infrared only | Hardware IR depth |
| **Cloud / Telemetry** | Zero (100% offline) | Zero (100% offline) | Microsoft TPM/OS |
| **License** | GPL-3.0 | MIT | Proprietary |

---

## System Architecture

```text
[ Wake / Lid Open / Screen Lock / Super Key / Locked App Focus ]
                             │
                             ▼
[ 1. Lock & Window Monitor ] ─► Linux: D-Bus + libXss + X11 active window watcher
                             ─► Windows: WTS session events + Win32 foreground hook
                             │
                             ▼
[ 2. Camera Capture Worker ] ─► Dedicated V4L2 (Linux) or DirectShow (Windows) thread
                             │
                             ▼
[ 3. YuNet Face Detection ]  ─► Locates face bbox and 5 facial landmarks (~5 ms)
                             │
                             ▼
[ 4. Canonical Alignment ]   ─► Affine similarity warp onto 112×112 template
                             │
                             ▼
[ 5. ArcFace 512-D Embed ]   ─► MobileFaceNet L2-normalized vector cosine similarity
                             │
                             ▼
[ 6. Anti-Spoofing Guard ]   ─► 5-cue liveness heuristics (glare, bezel, 3D, blink)
                             │
                             ▼
[ 7. Dynamic Island Card ]   ─► 148×148 pill morphs to 200×180 password fallback on miss
                             │
                             ▼
[ 8. Unlock Execution ]      ─► /dev/uinput (<25ms) / SendInput (<5ms) / AES-256 decrypt
```

See [docs/how_it_works.md](docs/how_it_works.md) for the subsystem deep dive and [docs/permissions.md](docs/permissions.md) for hardware permission details.

---

## Installation & Setup

### Linux (Linux Mint, Ubuntu, Debian, Pop!\_OS)

#### Option A: Self-Contained Debian Package (`.deb`) — Recommended
```bash
wget https://github.com/realsamay/Blink-Faceunlock/releases/download/v2.2.13/blink_2.2.13_amd64.deb
sudo apt install ./blink_2.2.13_amd64.deb
```
The `.deb` installer bundles an isolated Python 3.11 runtime with OpenCV, ONNX Runtime, D-Bus, cryptography, evdev, PyGObject, and the offline ONNX models pre-installed—zero external `pip` or OpenCV setup required.

Configure permissions, enroll your face, and enable the background daemon:
```bash
blink settings
systemctl --user enable --now blink.service
```

1. Open **Face ID & Password**, store your Linux desktop password (encrypted via AES-256-GCM), and enroll one or more face profiles.
2. Open **Blink Lock** to select protected apps, drag-and-drop files or folders into the vault, or install file manager context menus.
3. Open **About** anytime to check for and install new updates in-app.

#### Option B: Run from Source
```bash
git clone https://github.com/realsamay/Blink-Faceunlock.git ~/.local/share/blink
cd ~/.local/share/blink
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
./bin/blink settings
```

### Windows (Windows 10 & Windows 11 64-bit)

#### Option A: Windows Installer (`.exe`) — Recommended
1. Download [**Blink-Setup-x64.exe**](https://github.com/realsamay/Blink-Faceunlock/releases/download/v2.2.13/Blink-Setup-x64.exe) from GitHub Releases.
2. Run the setup wizard to install models, native binaries, context menus, and logon startup.

#### Option B: Setup from Source (PowerShell / CMD as Administrator)
```powershell
git clone https://github.com/realsamay/Blink-Faceunlock.git C:\Users\$env:USERNAME\Blink
cd C:\Users\$env:USERNAME\Blink
.\service\install-windows.bat
```

---

## CLI Reference

```text
blink [command]

System & UI Commands:
  daemon                Run the background Face ID & App Lock daemon
  settings              Open Blink Settings, Face Lab, and Blink Lock UI
  status                Print hardware, camera, encryption, and profile status
  autostart             Configure automatic startup on login
  install-desktop       Install application menu launcher and desktop entry
  test-scan             Preview the Dynamic Island scanning animation on desktop
  preview | web         Launch the local web dashboard on localhost:5050

Blink Lock & Updates:
  lock <path>           Encrypt a file or folder in-place (auto-unlocks if already locked)
  unlock <path>         Authenticate and decrypt a protected container
  shield                Launch biometric unlock shield (--path <file> | --app <key>)
  lock-app <app>        Add an application to Blink App Lock
  unlock-app <app>      Remove an application from Blink App Lock
  lock-desktop-app <.desktop>  Lock an application directly from its .desktop entry
  list-locked           List all protected apps, files, and folders
  install-context-menu  Install Nemo/Nautilus/Caja/Explorer context actions
  check-update          Check GitHub Releases for a newer Blink version
  update                Download and install the latest Blink release
```

---

## System Requirements

| Requirement | Linux | Windows |
| :--- | :--- | :--- |
| **Operating System** | Linux Mint, Ubuntu, Debian, Fedora, Arch | Windows 10 & 11 (64-bit) |
| **Desktop / Shell** | Cinnamon, GNOME, KDE Plasma, XFCE, MATE | Native Win32 Desktop & LogonUI |
| **Processor** | Dual-core 2.0 GHz+ (x86\_64 with AVX2 recommended) | Dual-core 2.0 GHz+ |
| **Camera** | Any V4L2 USB, laptop, or IR webcam | Any DirectShow USB, laptop, or IR webcam |
| **Active RAM** | ~140 – 180 MB | ~150 MB |
| **Unlock Latency** | `< 25 ms` (`/dev/uinput`) | `< 5 ms` (`SendInput`) |

---

## Frequently Asked Questions (FAQ)

### What is Blink Face ID?
Blink is an offline desktop biometric authentication application for Linux and Windows that unlocks your lockscreen, applications, files, and folders using on-device facial recognition instead of cloud servers.

### How can I get Apple Face ID or Windows Hello on Linux?
You can install Blink via the self-contained `blink_2.2.13_amd64.deb` on Debian/Ubuntu/Mint/Kali/Lubuntu distributions, enroll your face and password in `blink settings`, and Blink automatically enables its background service and permissions. It works with regular laptop webcams as well as IR cameras.

### How is Blink different from Howdy?
Unlike Howdy, which focuses strictly on Linux PAM authentication and works best with IR emitters, Blink works across standard RGB webcams on both Linux and Windows, includes 5-cue anti-spoofing liveness detection, features a floating Dynamic Island UI with smooth password morphing, provides per-app and AES-256-GCM folder/file locking (`Blink Lock`), and updates in-app.

### Does Blink send my face data or passwords to the cloud?
No. All YuNet detection, ArcFace 512-D embeddings, and AES-256-GCM encryption execute locally on your CPU with zero telemetry or external network requests (except optional manual checks against GitHub Releases when using the in-app updater).

### Which Linux desktop environments and file managers are supported?
Blink supports Cinnamon, GNOME, KDE Plasma, XFCE, and MATE on X11, and integrates right-click Lock/Unlock context menus into Nemo, Nautilus, and Caja (as well as Windows Explorer on Windows).

### How does Blink Lock protect folders and applications?
Locked files and folders are encrypted in-place with AES-256-GCM containers (showing red folder styling on Linux), while protected applications are intercepted upon window focus and require Face ID or password verification before opening upfront.

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See [LICENSE](LICENSE) for details.

---

**Website:** [blink-faceunlock.vercel.app](https://blink-faceunlock.vercel.app) | [Download Page](https://blink-faceunlock.vercel.app/download) | [Architecture](https://blink-faceunlock.vercel.app/about) | [Connect](https://blink-faceunlock.vercel.app/connect)
