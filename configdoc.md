# IoX Calendar Control

Authorize Google Calendar using **Authenticate** on this plugin's Configuration page. The OAuth integration must be registered for the read-only Calendar scope.

Open the configuration dashboard at **https://YOUR-EISY-IP:8780/**.

For a fresh installation, use the one-time setup code published on the authenticated Configuration page to create the dashboard password in HTML. The code expires after 15 minutes; restart the plugin to generate a fresh code if needed. Log in as `admin`. Existing passwords are retained when persistence is preserved. Administrators can recover access using `python3.12 calendar_web.py set-password` as the plugin's operating-system user in its installed directory.

Select calendars, add rules, then enable each rule after reviewing the event list. Every rule has an IoX node with Active, Data Valid, Enabled, Matched Events and Minutes Until Next Event statuses. No variables or unrestricted IoX access are required.
