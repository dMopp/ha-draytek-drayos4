# DrayOS 4 web UI: what is known

DrayTek does not document this interface. Everything here was found on a
**Vigor 165 with firmware 4.2.7_MDM2** by reading its web UI; other DrayOS 4
modems (e.g. Vigor 166) may differ. The captured pages, with invented values,
are the test fixtures in `tests/fixtures/*_fw4_2_7.html`.

## Transport

- HTTPS on port 443 (HTTP on port 80 works too if enabled on the modem).
- The modem needs **legacy TLS renegotiation**. The integration builds its own
  `SSLContext` with `OP_LEGACY_SERVER_CONNECT` for this connection only; Home
  Assistant's shared SSL contexts are never changed.
- The certificate is self-signed, so verification is off by default.
- The modem is addressed by IP, so the HTTP client must accept cookies from IP
  hosts (aiohttp: `CookieJar(unsafe=True)`).

## Session

### Login

`POST /cgi-bin/wlogin.cgi` with the form fields:

| Field | Value |
| --- | --- |
| `aa` | User name, base64 |
| `ab` | Password, base64 |
| `sFormAuthStr` | A token the client makes up (15 characters) |

Success is a `302` to `/` with the cookie `SESSION_ID_VIGOR`. A wrong login is
a `302` to `/weblogin.htm` without a cookie. The token the client sent stays
the session's form token for every later request.

### Logout

`GET /cgi-bin/wlogout.cgi?sFormAuthStr=…`

The modem allows one web session: a login and logout by the integration ended
a browser session on the same modem in a test.

### Without a session

`GET /` answers with a `302` to `/weblogin.htm`. The integration uses this
request, which sends no login, to see whether anything is still at the modem's
address before DHCP discovery moves an entry to another one.

## Pages

`GET /cgi-bin/V2X00.cgi?sFormAuthStr=…&fid=N` answers with a `302` to the page
under `/doc/`. That page is only filled after this redirect; fetched directly it
is an unfilled template.

| `fid` | Page | Used for |
| --- | --- | --- |
| 2356 | DSL status | Everything about the line |
| 168 | Physical connection | System and DSL uptime |
| 2201 | Reboot | Fields for the reboot form |

The dashboard (model, firmware, LAN MAC, `lanportStatus`) has its own redirect,
`GET /cgi-bin/cgidashboard.cgi?sFormAuthStr=…&fid=1`; `V2X00.cgi` with `fid=1`
opens the NAT page instead.

Uptimes are `h:m:s`; minutes and seconds are not always zero-padded
(`15:31:4`).

### DSL status

HTML tables. Some cells are filled by script
(`if('3'==3)document.write(...)`); the parser takes the literal.

- **Information:** type, hardware, firmware, power management mode, line state,
  running mode, and a vendor ID each for the modem (ATU-R) and the DSLAM
  (ATU-C). The ATU-C block repeats the ATU-R labels.
- **Per stream (down/up):** actual rate, attainable rate, path mode, interleave
  depth.
- **Per end (near/far):** trellis, bitswap, ReTx, SNR margin, attenuation, CRC,
  FECS, ES, SES, LOSS, UAS, HEC errors, RS corrections, LOS/LOF/LPR/NCD/LCD
  failures, NFEC, RFEC, LYSMB.
- Near end values are downstream, far end values upstream.
- `NFEC`, `RFEC` and `LYSMB` are framing parameters, not error counters.
- *Actual PSD* is printed garbled (`5. 4`, `-3.-4`) and is not used.

The redirect to this page takes about **12 seconds**, so a poll (login, DSL
page, physical connection, logout) takes about 15 seconds.

## Reboot

`POST /cgi-bin/reboot.cgi` with the fields of the reboot page. `sReboot` must
always be `Current`; the same form resets to factory defaults with `Default`.
The schedule fields `nSch1`..`nSch4` are sent back unchanged.

Not yet tested on a real modem.

## What there is not

DrayOS 4 shows no CPU load, memory use or port speed.
