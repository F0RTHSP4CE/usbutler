# usbutler — usb butler / F0 door ACS (access control system)
hardware:
- raspberry pi
- nfc reader ACR122U
- relay hat
- push button

optional:
- dc-dc converter for lock solenoid

## run
1. install docker and docker compose
2. connect usb nfc reader
3. 
    ```
    cp .env.example .env
    cp .env.secrets.example .env.secrets
    nano .env
    nano .env.secrets

    docker compose up --build -d
    ```
4. api docs: http://ip:8000/docs
5. web ui: http://ip:8000/login

## HTTP hooks

Sign in with `ADMIN_PASSWORD` and open **HTTP Hooks**. Add a hook with an HTTP
method, URL, and optional headers and body. **User** covers successful card
and API opens, including the admin web UI. **Button** covers debounced physical
button presses. **Both** covers either event. Saved changes apply without a
restart.

Use Jinja expressions and `if` blocks in the URL path or query, header values, and
body. The URL needs a fixed HTTP(S) host. Available variables are `door_id`,
`door_name`, `gpio_pin`, `event_type` (`card`, `api`, or `button`), `username`,
`user_id`, `on_behalf_of`, and `timestamp` (UTC ISO 8601). Identity fields may
be `none`. Use `urlencode` for URL values and `tojson` for JSON values.

For example, use `POST` with URL
`https://example.org/events?door={{ door_name | urlencode }}`, headers
`{"Content-Type": "application/json"}`, and this body:

```jinja
{
  "event": {{ event_type | tojson }},
  "door": {{ door_name | tojson }},
  "message": {% if event_type == "button" %}"Button pressed"{% elif username %}{{ ("Opened by " ~ username) | tojson }}{% else %}"Door opened"{% endif %}
}
```

Hook delivery runs alongside Telegram in the background. Each matching hook gets
one attempt with five-second connect and read timeouts. Hook credentials in
URLs, headers, or bodies are stored in the database and can be read by admins.

## Door jingles

Sign in with `ADMIN_PASSWORD` and check **Play jingles** next to each eligible
door on the **Doors** page. The checkboxes save immediately. After a successful
card or API open, the app picks one clip at random, at most once every 12 hours
per user across all enabled doors. API opens with `on_behalf_of` use that exact
username's clips and cooldown. Physical buttons are silent.
Set **Jingle volume** on the **Doors** page to control playback across all doors.
Volume changes save automatically.
The default is 100%. Set it to 0% to mute jingles without starting a cooldown.
Use **Reset all jingle cooldowns** on the **Doors** page to let everyone play
another jingle on their next eligible door opening.

When upgrading from daily cooldowns, existing records expire at their previously
scheduled midnight in the old `JINGLE_TIMEZONE` (UTC by default).

In the web UI, open **Jingles** to see each user's clips and listen to, upload,
replace, or delete them directly in the table.

Use `X-API-Key` to manage clips for any user under `/api/users/{user_id}/jingles`.
`GET` lists the slots and `POST` uploads a new clip, replacing the oldest when
all three slots are full. Append `/{slot}` for `GET` (WAV playback), `PUT`
(replace or fill that slot), and `DELETE`. Send the file as the request body.
Uploads accept uncompressed 8-, 16-, 24-, or 32-bit integer PCM WAV files up to
15 seconds and 10 MB (10,000,000 bytes). The default fade-out is 1 second for a
5-second clip, 3 seconds for a 10-second clip, and 5 seconds for a 15-second clip.
For clips shorter than 5 seconds, the fade covers the last 20%. Clients that
already process the audio, such as Botka, can pass `?fade=false` on `POST` and
`PUT` to store the validated WAV as supplied.

```sh
curl -X POST -H "X-API-Key: $USBUTLER_API_KEY" -H 'Content-Type: audio/wav' \
    --data-binary @jingle.wav http://localhost:8000/api/users/42/jingles
```

### Raspberry Pi audio

Set the onboard headphone jack as the Pi's system default. The default backend,
`alsa`, plays through the ALSA `default` device. The privileged Compose service
can access the Pi's audio devices. If the host defines its default in
`/etc/asound.conf`, bind-mount that configuration into the app container at
`/etc/asound.conf:ro` so ALSA resolves the same default.

If the host uses PipeWire, set `JINGLE_AUDIO_BACKEND=pipewire` in `.env` and
make the host audio session available in a Compose override. Replace
`/run/user/1000` with the running PipeWire session's socket directory. The
player follows the default sink selected on the host.

```yaml
services:
  usbutler:
    environment:
      PIPEWIRE_RUNTIME_DIR: /run/host-audio
    volumes:
      - type: bind
        source: /run/user/1000
        target: /run/host-audio
        read_only: true
        bind:
          create_host_path: false
```

## supported cards
- mifare
- emv (bank, apple pay)
- ntag

## rotating mifare data credentials

Opted-in MIFARE Classic fobs store a UUIDv4 in a dedicated 16-byte data block.
The immutable card UID bootstraps old fobs, but is no longer accepted after the
first data UUID has been verified. Current and recent UUIDs remain valid so an
uncertain write cannot lock out a user.

- Rotation is disabled by default for every user and can be enabled in the
  admin UI.
- `MIFARE_DATA_ROTATION_ENABLED` is the global write kill switch. Disabling it
  does not restore UID fallback for already enrolled cards.
- `MIFARE_DATA_BLOCK` selects the dedicated data block (default `4`). Never use
  block 0 or a sector trailer, and reserve the selected block for USButler.
- `MIFARE_UUID_HISTORY_LIMIT` controls confirmed UUID retention (default `3`).
- Successful, read-back-verified rotation is limited to once per rolling 24
  hours. An unconfirmed pending target is retried on later presentations.
- `MIFARE_WRITE_MAX_ATTEMPTS` and `MIFARE_WRITE_RETRY_DELAY_SECONDS` bound
  same-presentation retries (defaults `3` and `0.15`).
- `MIFARE_CLASSIC_KEY_A` configures data-sector Key A (factory default
  `FFFFFFFFFFFF`) and belongs in `.env.secrets`.

This invalidates stale UID-only copies; it is not cryptographic proof of card
authenticity. A readable MIFARE Classic data block can itself be copied.

## unsupported (!) cards
- google pay (work in progress (actually no))
- 125khz (em4100) — nfc reader limitation

## credits
- backend, frontend and gpio stack — @mike_went
- emv reader stack — @rozetkinrobot, @mike_went
- emv nfc protocol — inspired by @flipperzero source code
