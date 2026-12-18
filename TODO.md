# TODO

## Next

* monitor: count each shutdown it initiates in the day's file, reset the count
  with any grant or settings change, and from the third make the countdown short.
* monitor: drop the whole 40 s startup wait, the network warmup included.
* monitor: in the grace period, the final `order_shutdown(0)` comes 10 s after the
  countdown would have ended, ignoring an `OSError`, and `os_tooling.shutdown` goes.
* monitor and installer: close Safe Mode, where the scheduled task does not run,
  by `reagentc /disable` at each start, restored by the uninstall.
* monitor: drop the rule that the window is at least an hour, in
  `is_hours_window`; the page's own check, night after day, is enough. Until
  the release a shorter window comes back refused.
* server: a parent changes their own password on the page; until then
  `set_password.py` by the maintainer.
* server: a lost-password page where a parent sets a new password with their login
  and the token of one of their children.
* server: a second parent joins the family by an invite link from the first
  parent's page.
* installer: on a machine with several children, the uninstall asks whether to
  take off one child or everything. Today it always removes everything.
* installer and server: with a server, the time limits are set only on the page
  (default 2 hours, no night), and offline the installer asks for 24-hour times.
* server: the settings page confirms a save plainly.
* server: add instructions for several children on one computer to /install.
* server and installer: a setup code works only once, and a reused one is refused
  with "get a new code on your page".
* server: the dashboard's last sync shows a moon when it was night for the child.
* server: a feedback page linked from the dashboard, with a link to rate enoughy
  on AlternativeTo.

## Later

* server and monitor: a "No night today" button on the dashboard, sent through
  the sync like a grant and pinned to the parent's date, so one delivered after
  midnight expires. Monitor release and server deploy go together.
* monitor: a window whose night starts before its day starts, `["5:00", "1:00"]`,
  is a day that runs past midnight. The daily limit still resets at 0:00.
* monitor: rewrite in C#, as a Windows service with a signed installer.
* monitor: restricted internet instead of shutdown when the time is up, by a
  firewall rule for the child's account that allows only a whitelist.
* server: several devices for one child, sharing one budget. Through the existing
  grants: one device's use becomes a negative grant for the others, so the
  monitor does not change.
* monitor: a naive filter of adult content, either by a family-safe DNS
  setting or by a local list of porn domains.

## Open questions

* monitor: child can change the time zone.
* installer: tighten the rights on the shared folder. The child has Modify on
  all of `EnoughyShared\<child>`, where SYSTEM writes too, but needs to write
  only `extra_time.txt`: read on the folder, write without delete on that file
  should do. Not tried; needs the installer run again on installed PCs.
* android: enoughy as device owner, installed by a QR code at first setup.
  Only sensible for new phones (needs a factory reset) and as one budget shared
  with the PC. 