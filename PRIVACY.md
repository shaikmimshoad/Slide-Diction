# Slide Diction for Google Classroom — Privacy Policy

**Last updated:** December 15, 2026

## 1. Overview

Slide Diction for Google Classroom is a browser extension designed to work with the Slide Diction desktop application. It helps users download and organize course materials from Google Classroom.

We respect your privacy. The extension does not collect, sell, rent, or transmit your personal data to the developer. It does not send your Google Classroom course information or downloaded files to the developer's servers or other third-party servers for analytics, advertising, or tracking.

The extension accesses information only when necessary to provide its features and after the user has accepted the extension's in-popup notice.

## 2. Information Accessed & How It Is Used

When you accept the in-popup notice and use the extension on Google Classroom, it may access the following information:

- **Course metadata:** Course names, section names, and available teacher names and profile photos. This information is used to identify courses and organize them in your local Slide Diction desktop application.
- **Attachment details:** File names, topic names, and download links for files displayed in Google Classroom. These details are used to identify and download the files you select.
- **Download information:** File identifiers and related download status information are used to recognize previously downloaded files and display their download status.
- **Local extension settings:** Consent status, desktop application pairing information, browser Downloads folder information, and other settings needed for the extension to function.

The extension does not intentionally collect information unrelated to its Google Classroom functionality.

## 3. Data Storage, Sharing & Transfers

### Communication with Google services

The extension communicates with Google Classroom, Google Drive, and related Google services to retrieve the course information, teacher profile images, and files required for the features you use.

These requests are made to Google's services using your browser's existing Google account session and applicable access permissions.

### Communication with the Slide Diction desktop application

When the desktop application is connected, the browser extension communicates with it locally through Chrome Native Messaging.

Course information and supported file data are transferred directly between the browser and the desktop application on your computer. This communication does not require a remote server or an internet-based intermediary operated by the developer.

### Local data storage

The extension uses browser storage (`chrome.storage.local`) to save information required for its operation, including consent status, pairing information, learned Downloads folder information, and downloaded file identifiers.

Downloaded files are saved locally or transferred to the Slide Diction desktop application, depending on the available connection and download workflow.

### Data sharing

The developer does not receive users' Google Classroom information, teacher information, downloaded files, or local extension settings through the extension.

The extension does not use this information for advertising, analytics, profiling, or tracking. It does not intentionally transmit this information to the developer's servers or unrelated third-party services.

## 4. Permissions Used

The extension requests the following permissions:

| Permission | Purpose |
|---|---|
| `downloads` | Download selected Google Classroom files and monitor browser download activity. |
| `storage` | Store consent information, pairing settings, download folder information, and downloaded file identifiers locally. |
| `nativeMessaging` | Communicate with the Slide Diction desktop application installed on the user's computer. |
| `host_permissions` | Access Google Classroom, Google Drive, Google Docs, Google user-content services, and Google profile image services to retrieve course information, display download controls, download selected attachments, and retrieve available teacher profile photos. |

The extension uses these permissions to provide its stated functionality.

## 5. User Control & Data Deletion

- Users must accept the in-popup notice before using the extension's main functionality.
- Users initiate downloads by selecting the available **Download** or **Download all** controls.
- Users can connect the extension to the Slide Diction desktop application when they choose to use its desktop integration.
- Users can use **Restart Extension** in the extension popup to reset the saved pairing information, browser folder information, pending course information, and downloaded-file history maintained by the extension.
- Uninstalling the extension removes its browser-managed extension storage. However, files already downloaded to the computer or information already transferred to the Slide Diction desktop application are not automatically deleted by uninstalling the extension.
- Users can manage or delete downloaded files and desktop application data separately through their computer and the Slide Diction desktop application.

## 6. Contact

For questions, support requests, or privacy-related concerns, please open an issue through our GitHub repository:

**GitHub Issues:** https://github.com/shaikmimshoad/Slide-Diction/issues

**Project Repository:** https://github.com/shaikmimshoad/Slide-Diction

## 7. Changes to This Privacy Policy

This privacy policy may be updated when the extension's functionality or data-handling practices change. Any updated version will be published in this repository with a revised update date.
