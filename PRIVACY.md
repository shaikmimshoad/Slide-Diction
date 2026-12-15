# Slide Diction for Google Classroom — Privacy Policy

**Last updated:** December 2026

## 1. Overview
Slide Diction for Google Classroom is a companion extension for the Slide Diction desktop application. We respect your privacy and do **not** collect, sell, rent, or transmit your personal data to the developer or any third-party servers.

## 2. Information Accessed & How It Is Used
After you accept the in-popup notice, the extension reads only the data needed to save your course files locally when you interact with Google Classroom:
- **Course metadata:** Course name, section, and teacher name/profile photo (used to create and match course cards in your local Slide Diction app).
- **Attachment details:** File names, topics, and download links for items you choose to download via **Download** or **Download all**.
- **Local state:** Your consent status, desktop app folder pairing info, learned browser Downloads folder path, and already-downloaded file IDs so already-added files show a green tick.

## 3. Data Storage, Sharing & Transfers
- All communication stays strictly on your own computer between your browser and the Slide Diction desktop app via **Native Messaging** (no remote servers and no local network servers).
- Browser state is stored locally in `chrome.storage.local` on your device.
- No user data is transferred to third parties, used for advertising, or used for analytics or tracking.

## 4. Permissions Used
| Permission | Purpose |
|------------|---------|
| `downloads` | Save tagged files locally when Slide Diction is closed and detect your browser Downloads folder |
| `storage` | Store consent, pairing paths, learned Downloads directory, and downloaded file IDs locally |
| `nativeMessaging` | Connect directly with the local Slide Diction desktop application on your computer |
| `host_permissions` (`classroom.google.com`, `drive.google.com`, `docs.google.com`, `drive.usercontent.google.com`, `*.googleusercontent.com`, `*.ggpht.com`) | Show Download buttons on Google Classroom, fetch attachments you click to download, and read course teacher thumbnails |

## 5. User Control & Data Deletion
- Nothing is downloaded unless you click **Download**, **Download all**, or **Connect Slide Diction**.
- Click **Restart Extension** in the extension popup at any time to clear saved app paths, folder locations, pending courses, and downloaded file history.
- Uninstalling the extension removes all extension-stored browser data.

## 6. Contact
For questions or support, please open an issue at: [GitHub Issues](https://github.com/shaikmimshoad/Slide-Diction/issues)
