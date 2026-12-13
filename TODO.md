# TODO

## Next

* monitor: drop the rule that the window is at least an hour, in
  `is_hours_window`; the page's own check, night after day, is enough. Until
  the release a shorter window comes back refused.
* server: a parent changes their own password on the page; until then
  `set_password.py` by the maintainer.
* server: a second parent joins the family by an invite link from the first
  parent's page.
* installer: on a machine with several children, the uninstall asks whether to
  take off one child or everything. Today it always removes everything.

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
* monitor: restrict time after repeated shutdowns / restarts. Idea: a
  per-child flag in memory only, set once a tick has had time left, gives the
  180 s countdown, otherwise 60 s, so a boot with the time already up or the
  night already on gets the short one.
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