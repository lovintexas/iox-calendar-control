# IoX Calendar Control

Authorize Google Calendar using **Authenticate** on this plugin's Overview page. The OAuth integration must be registered for the read-only Calendar scope.

During first-time setup, use the clickable dashboard link in the Overview setup notice; after setup, the link remains in Configuration Help. If it is unreachable, open **https://YOUR-DEVICE-IP:8780/** using the same device address as the plugin manager.

For a fresh installation, use the one-time setup code published in the authenticated Overview notice (also in Configuration Help) to create the dashboard password in HTML. The code is removed from both views after password creation or expiration. It expires after 15 minutes; restart the plugin to generate a fresh code if needed. Log in as `admin`. Existing passwords are retained when persistence is preserved. Administrators can recover access using `python3.12 calendar_web.py set-password` as the plugin's operating-system user in its installed directory.

Select calendars, add rules, then enable each rule after reviewing the event list. Every rule has an IoX node with Active, Data Valid, Enabled, Matched Events and Minutes Until Next Event statuses. No variables or unrestricted IoX access are required.
