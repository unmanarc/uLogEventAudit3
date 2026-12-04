# Shared configuration

All three services use `/etc/ulogeventaudit3/` by default. Pass `-c <directory>`
to each executable to use another common root. Relative paths resolve from that
root, including paths in files stored under `services/`.

```text
etc/ulogeventaudit3/
├── appvars.conf             # Deployment values and shared credentials
├── services/               # Technical service settings; normally unchanged
│   ├── webserver.conf
│   ├── alerts.conf
│   └── log2json.conf
├── ssl/
│   ├── server.crt          # HTTPS server certificate
│   ├── server.key          # HTTPS server private key
│   └── auth-ca.crt         # CA trusted for uFastAuthD3 connections
└── managed/                # Mutable collections managed through the GUI
    ├── alert-inputs.d/      # JSON listeners for the alert engine
    ├── syslog-inputs.d/     # Syslog/audit listeners for the converter
    ├── outputs.d/          # Converter destinations
    ├── rules.d/            # Alert rules
    ├── actions.d/          # Alert actions and delivery credentials
    └── syslog_modules.d/   # Custom parser definitions
```

`appvars.conf` and the three service files use Boost INFO syntax. Every service
loads the same `AppVars` section from `appvars.conf`; service configuration uses
case-sensitive `%Name%` references. Keep AppVars values literal, without nested
placeholders. Set `AlertsPSK` and `Log2JSONPSK` once, with independently generated
values. Both backend RPC clients and the web RPC server consume those shared
secrets. Generate each value with:

```bash
python3 -c 'import secrets; print(secrets.token_hex(32))'
```

PSKs are literal text, following `Application/FastRPC1Client`: they are passed to
`tlsKeys.loadPSKAsClient(identity, psk)` without decoding. Hexadecimal is only the
default generator's output format; base64url and other non-whitespace ASCII text
are accepted too. The application requires 32..128 characters, rejects placeholders
and requires distinct service keys. Generate random values rather than passwords;
the command above provides 256 bits of entropy. Invalid configuration fails
startup without logging secret values. The library selects the DHE-PSK cipher
suites and TLS defaults when PSK credentials are loaded. The server registers
each identity with `tlsKeys.addPSKToServer(identity, psk)` and hands accepted
connections directly to FastRPC using `socket->getPeerName()`. The acceptor
invokes this callback only after the TLS handshake authenticates the identity.

RPC uses TLS 1.2 with `DHE-PSK-AES256-GCM-SHA384` or
`DHE-PSK-AES128-GCM-SHA256`, matching the library's current PSK implementation.
Ephemeral DH provides forward secrecy. The handshake authenticates identities
`ALERTS` and `LOG2JSON`; FastRPC starts immediately afterward, with no separate
API-key message. There is no certificate or non-DHE PSK fallback. HTTPS and
uFastAuthD3 upstream connections continue to use their certificates and CA.

Set `RPCServerHost` to the hostname used by RPC clients and `RPCListenAddr` to
the server's bind address. `AuditURL` is the sole public browser origin, independent
of listener and proxy destinations. `AuthHost` is the common uFastAuthD3 upstream
for APISync, the authentication handler and the embedded login portal; their
ports remain separate. A split upstream deployment can override the relevant
host in `services/webserver.conf`. Certificates must cover the hostnames used
by HTTPS and uFastAuthD3 clients. RPC authenticates the server by its PSK instead
of a hostname certificate. Replace the bundled example TLS files before deployment.

`ApplicationAPIKey` identifies this application to uFastAuthD3. `UL3_API_KEY`
and `UL3_APP` override its key and application name for the web process. The
web runtime reserves `%APIKEY%` and `%APP%` for those effective values.

At each startup, `ul3_web` also sends its icon and logo through uFastAuthD3
`updateApplicationBranding`, using the same application credentials and APISync
connection. Enable the application's synchronization service in uFastAuthD3.
`WebService.Branding.IconPath` and `LogoPath` select PNG files; the defaults are
`/var/www/ulogeventaudit3/global/assets/images/icon.png` and `logo.png` in the same
directory. The shipped configuration follows `%WebResourcesDir%`. Limits are
64 KiB for the icon and 256 KiB for the logo, before base64 encoding. Unreadable,
empty, oversized or malformed files are skipped, preserving their remote images. Upload
failures produce a warning and allow startup to continue. Each successful upload
replaces the corresponding image, including images previously set manually.
PNG loading uses the shared `uFastAuthD3::APISync::loadPNG` helper; other clients
can use `loadJPG` for JPEG data URLs.

Login stays under `/login/` on `AuditURL`; no public login-portal URL is needed.
The proxy supplies the application API key and scopes portal cookies to `/login`.
Authentication-handler cookies retain their original paths for session refresh.
After the audit session is validated, the header calls the shared `auth.js` helper
`ufad3LoadProfileImage(document.getElementById("account-avatar"))`. It fetches the
current user's photo from `/auth/api/v1/getProfileImage` through the same proxy.
Use a uFastAuthD3 version that provides this helper. The photo is returned
separately from the JWT; missing or unavailable photos retain the default icon.
In uFastAuthD3, enable embedded authentication for the application, allow
`AuditURL` as its login origin, set its default/allowed redirect to `AuditURL/`,
and set its callback to `AuditURL/auth/api/v1/callback`. `loggedIn=false` on the
login redirect retains the portal's handling of expired or rejected sessions.

Each service creates `managed/` recursively at startup. The alert engine also
creates its input, rule and action directories; the converter creates its input,
output and parser directories. Configured directory overrides are created too,
including missing parents. Existing directories and files are preserved. A path
that cannot be created, or points to a regular file, causes startup to fail with
a diagnostic.

Configuration and credentials install with permissions `0600`. The service
account needs write access to JSON collection directories for GUI saves.
Restart services after editing shared deployment values or service settings.
GUI-managed collection changes follow the save/reload behavior shown in the UI.

The old per-executable configuration trees, INI files, RPC API-key fields and
RPC CA/certificate settings are no longer used. Restart all three services together
after configuring the new PSKs; the previous RPC authentication protocol is incompatible.
`tools/setup-dev.py` generates this same unified layout for local development;
it preserves existing files and does not migrate older development directories.
