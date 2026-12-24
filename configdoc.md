# Google Calendar Control

Authorize Google Calendar using **Authenticate** on this plugin's Configuration page. The OAuth integration must be registered for the read-only Calendar scope.

Open the configuration dashboard at **https://YOUR-EISY-IP:8780/**.

For the first test installation, use SSH to set the local dashboard password by running `python3.12 calendar_web.py set-password` as the plugin's operating-system user in its installed directory. No default password is provided. Log in to the dashboard as `admin`.

Select calendars, add rules, then enable each rule after reviewing the event list. Every rule has an IoX node with Active, Data Valid, Enabled, Matched Events and Minutes Until Next Event statuses. No variables or unrestricted IoX access are required.
