# SnapCast Remote

Free, static live screen sharing with consent-based remote help. Hosted on GitHub Pages; no server,
database or account.

- The person at the computer presses **Wadaag shaashaddayda** (share my screen) and sends the link.
- The helper opens the link, enters a name and joins: they see the screen live (WebRTC, peer-to-peer).
- With **SnapCast USB Manager** on that computer (Remote Support → Allow remote support → 6-digit code),
  the helper can request control. The owner approves in SnapCast; mouse, keyboard, text and app
  management (system info, apps, install, remove, update, backup) then work, and every install,
  removal, update or backup is approved again on the owner's screen.

Android app: `SnapCast.apk` opens this site directly (share sheet for invitation links).

Files: `index.html`, `styles.css`, `app.js` (sessions, relay, control surface, management panel),
`agent.js` (client for SnapCast's local agent on 127.0.0.1:47821), `peerjs.min.js` (PeerJS 1.5.5, MIT), `qrcode.js` (qrcode-generator, MIT).

The free public PeerJS server only introduces the two browsers; video and control go directly between
them. Very strict networks can block direct connections (a TURN relay would be needed).
