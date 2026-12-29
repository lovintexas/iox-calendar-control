# IoX Calendar Control — Privacy Policy

Effective December 29, 2026

## Overview

IoX Calendar Control is a locally installed plugin for
Universal Devices eisy and Polisy controllers.

## Google Calendar Data

The plugin requests read-only access to Google Calendar
using the following OAuth scope:

https://www.googleapis.com/auth/calendar.readonly

The plugin accesses calendar names, event titles,
descriptions, locations, dates, times, recurrence
information, and event colors to provide calendar
monitoring and IoX automation functionality.

The plugin does not create, modify, or delete Google
Calendar events.

## Data Usage

Google Calendar data is used to match user-defined rules,
determine event status, calculate countdowns, and display
calendar information in the local web interface.

Google user data is not sold or used for advertising,
marketing, profiling, or training artificial intelligence
models.

## Data Storage and Security

Plugin configuration and cached calendar information
are stored locally on the user's eisy or Polisy.

The local web interface uses HTTPS and password
authentication.

OAuth tokens are managed by the Universal Devices
platform and are not exported to the plugin dashboard
or calendar cache.

## Data Sharing

The plugin is designed to operate on the user's local
controller and does not transmit calendar information
to a developer-operated server.

Calendar-derived rule status is reported to the user's
IoX controller for automation purposes.

Users are responsible for protecting their local
configuration, cached data, and backups.

## Data Retention and Deletion

The plugin retains its last successful calendar snapshot
until it is replaced by a subsequent successful refresh.

Users may revoke Google Calendar authorization through
their Google Account permissions.

Locally retained information can be removed by deleting
the plugin's persistent data. Revoking authorization
does not automatically delete existing local data or
backups.

## Google API Policy

IoX Calendar Control's use of Google API data is subject
to the Google API Services User Data Policy, including
the Limited Use requirements:

https://developers.google.com/terms/api-services-user-data-policy

## Contact

For privacy questions or assistance:

lou.apostolakis@gmail.com

Project repository:

https://github.com/lovintexas/iox-calendar-control
