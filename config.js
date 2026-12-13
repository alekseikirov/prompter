// Address of the Prompter server (server/ folder, deployed on Railway).
// Used for the phone remote (WebSocket) and for syncing scripts between devices.
// Empty = no server: the remote and sync are unavailable, everything else works.
window.PROMPTER_SERVER = window.PROMPTER_SERVER || 'https://prompter-production-ac553d49.up.railway.app';
