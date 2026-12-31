# IoX Calendar Control — 0.1.11 development preview

A standalone plugin for eisy/Polisy. It reads Google Calendar, matches events against user-defined rules, and reports each rule to IoX as a node. The local HTTPS dashboard shows the calendar list, actual fetched events, matching rules, next event, countdown, sync status, per-calendar counts and recent diagnostics.

## Test installation

1. Extract this source ZIP in a new development directory, then copy the source files into your Git repository. Do not overwrite an installed plugin's persistence, TLS keys, or logs. Commit and create a test store entry using the standard local plugin installation procedure. This package does not include store credentials or registration.
2. The store entry must be configured for Google's OAuth provider and scope `https://www.googleapis.com/auth/calendar.readonly`. Configure the OAuth integration separately; it is not encoded into `server.json`. A Google Drive token from another plugin does not grant Calendar access. Authenticate from this plugin's Overview page. A setup notice prompts you when Google authorization is needed.
3. HTTPS port **8780** is the default. During first-time password setup, the plugin Overview shows a clickable dashboard URL (detected private LAN address or safe hostname) alongside the one-time code. Configuration Help retains the clickable URL after setup. If the detected address is unreachable, substitute the device address used to reach the plugin manager. Confirm it is unused and allow your trusted LAN to reach it. Keep it off the public Internet. `calendar_web.py` generates a local self-signed certificate/key in `persist/` on first launch; the browser will not trust it automatically. A certificate signed by your existing trusted CA may be installed as `persist/web.crt` and `persist/web.key` after stopping the plugin. Protect the private key.
4. On a fresh installation, open the authenticated plugin Overview page and copy the one-time web setup code from the notice (also in Configuration Help). Open the HTTPS dashboard, create a password of at least 12 characters, and sign in as `admin`. The setup code expires after 15 minutes and cannot be reused. The plugin removes it from the notice and Configuration Help after successful password creation or expiration. Platform notice storage/history may retain old text, which is why only the expiring code is published; never publish the permanent password or OAuth credentials. Restart the plugin for a new code before password creation. A previously configured password is preserved across updates when the persistence directory is retained. Never share the setup code. For password recovery or if the plugin manager is unavailable, use SSH as the plugin owner:

   ```sh
   cd /var/eisyui/ns/plugin_N
   sudo -u plugin_N /usr/local/bin/python3.12 calendar_web.py set-password
   ```

   The password is entered interactively and stored as a salted PBKDF2 hash in `persist/`. The admin web password is independent of the IoX password.

5. The initial configuration selects no calendars and has no rules. After Google authorization, select the desired calendars on Settings and save. Inspect Events and the calendar breakdown. New rules are enabled by default. Review matching events and disable the rule if needed. No IoX variables or unrestricted ISY access are required.

## IoX nodes and automation

The controller reports connection, calendar validity, Google connection, event counts and the earliest enabled rule's countdown. Each rule has a stable node address generated on creation. Renaming a rule retains its address. Deleting a rule requests deletion of its IoX node; remove or update IoX programs that reference it before deleting. Disabling a rule explicitly reports inactive, invalid, and countdown -1.

| Rule driver | Meaning |
|---|---|
| ST | Active: one or more matching events are currently in progress |
| GV1 | Data Valid: complete current snapshot, and rule enabled |
| GV2 | Enabled: configured rule is enabled |
| GV3 | Number of matching events in the fetched window (including the previous day) |
| GV4 | Whole minutes **until the next future matching event's start**, or -1 if no upcoming event within the window |

The countdown uses the floor of seconds / 60. A value of 60 lasts for the minute from 60:59 to 60:00 before an event; 0 is the last minute. At the event start, the countdown advances to the next future event or -1. It does not count down while data is invalid. Active follows the actual event's start/end (no offsets). Overlapping matched events keep Active true. A rule may match its selected calendar or all selected calendars by case-insensitive title, location, description, or any of those text fields, using exact or contains matching. Event color is available as an exact-match criterion. The picker discovers the label palettes of selected calendars, including the expanded standard colors and any custom colors. Legacy color-ID rules remain compatible; new colors match the actual assigned label RGB across selected calendars. Calendar default matches only events without an explicit color or label, even if the calendar's display color is identical.

Example IoX condition: **Data Valid is True AND Enabled is True AND Minutes Until Next Event is 60**. Use another program for the event ending, or test Active as appropriate. If using range comparisons, also test countdown >= 0 so -1 is not confused with imminent events. IoX program behavior, including its Else path, is up to the user's automation. Do not treat an invalid status as proof that a building is empty. New rule nodes are not a direct command to any equipment.

## Data and failure behavior

- Calendar discovery includes shared and hidden calendar-list entries when Google returns them; free/busy-only calendars cannot be selected for matching. Only explicitly selected calendars are fetched.
- Google API requests expand recurring events, follow every next-page token, deduplicate within a calendar by event ID, and skip cancelled events. The window starts one day in the past and ends at the configured lookahead (default 30 days). Ongoing events are included because Google's lower bound filters by event end. All-day events use the calendar timezone and exclusive end date.
- Event color dots display Google's event color, or the calendar's default color. Row shading and status labels reflect active, upcoming, ended, disabled, stale or error states independently. The plugin requests event labels and per-calendar palettes with Google's read-only API. For legacy events it also uses the original color-ID palette as display metadata, with calendar color as a fallback. Missing or unresolved label metadata invalidates refreshes when an enabled color rule depends on that calendar; prior IoX rule values are retained. Text-only rules can continue if optional label metadata is unavailable. No additional OAuth scopes are required.
- The Google fetch defaults to every 60 seconds; the rule clock evaluates every two seconds. Google connection failure, incomplete pagination, invalid responses, selected-calendar access loss, or stale/changed configuration invalidates the complete snapshot. Last-good events remain visible. Enabled nodes hold last reported Active/countdown on failure while Data Valid becomes false. An initial cached snapshot never becomes trusted until a successful live fetch.
- Configuration, last-good snapshot, web password hash and self-signed certificate are stored locally in `persist/`; no OAuth credentials are exported to the dashboard or cache. The platform manages OAuth tokens. Snapshot content contains calendar titles, events and descriptions; protect backups and directory access. Tests do not send data to Google or IoX.
- Limits: 100 rules, 250 calendars, 20,000 events, bounded requests. Exceeding a limit fails closed instead of truncating silently.

## Development status

Version 0.1.0 was tested on eisy with live Google authorization, a matching event, and the IoX countdown node. Version 0.1.1 adds the one-time browser setup flow, event and status colors, a bounded process shutdown path and quieter TLS handshake handling; live shutdown, persistence, and event colors were tested on eisy. Version 0.1.2 adds event-color matching. Version 0.1.3 adds a visual color picker with named swatches. Version 0.1.4 adds expanded and custom event color labels and automatic palette discovery; Cherry Blossom matching was verified on eisy. Version 0.1.5 adds initial setup and authorization notices on the plugin Overview. Version 0.1.6 adds automatic dashboard address detection and Configuration Help link. Version 0.1.7 combines the clickable setup link and one-time code in one notice, which clears after setup. The new version is tested offline against simulated API responses, node publication, HTTPS authentication and STOP callback behavior; it must be tested on eisy before deploying to Polisy. Version 0.1.8 replaces the default light bulb icons with generic controller icons and adds a Google OAuth privacy policy. Version 0.1.9 corrects plugin shutdown timing for reliable restart and update operations. Version 0.1.10 enables new rules by default while preserving existing rule settings. Version 0.1.11 fixes calendar snapshot permissions so backups can read the cache while retaining atomic writes. Existing CalendarRules remains separate; only connect new IoX programs after testing.

Run tests with `python3.12 -m unittest discover -s tests -v`.
