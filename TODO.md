# TODO

## Next

* server: the exports give their times in UTC, not Prague's. The grants'
  `created` and `applied` and the screen time's `updated_at`, with UTC in the
  column headers; `last_tick` stays the device's clock.
* server: test against the reports of all released monitor versions, since it
  has to stay compatible with every one still installed (see `DEVELOPING.md`).
* monitor: drop the rule that the window is at least an hour, in
  `is_hours_window`; the page's own check, night after day, is enough. Until
  the release a shorter window comes back refused.
* server: a parent changes their own password on the page; until then
  `set_password.py` by the maintainer.
* server: a second parent joins the family by an invite link from the first
  parent's page.
* installer: the message for a refused setup code says "it may be over an hour
  old"; since the server keeps a code for a day, "over a day old". And a 503
  from `/api/setup` is the server pausing setup after too many wrong codes:
  say "Too many wrong codes today, try again tomorrow" instead of the bare
  status. Next installer release (`installer.iss`, `FetchCredentials`).

## Later

* server and monitor: a "No night today" button on the dashboard, sent through
  the sync like a grant and pinned to the parent's date, so one delivered after
  midnight expires. Monitor release and server deploy go together.
* monitor: a window whose night starts before its day starts, `["5:00", "1:00"]`,
  is a day that runs past midnight. The daily limit still resets at 0:00.
* server and monitor: the child's page in the time of the child's computer.
  The dashboard's "Last seen" and waiting grants are in the time of the
  parent's browser; the week's "today", the date on `/codes` and the exports
  are still Prague's. The monitor sends how many minutes its clock is ahead of
  UTC with each sync, the server keeps it in a new column of `status` and
  shows that child's times and days by it, Prague's for a monitor too old to
  say. An offset is no zone, it knows nothing of summer time: one that agrees
  with Prague's at the sync can be taken for Prague's zone, so nothing changes
  for a Czech family. The column goes into the live database before the
  deploy, and the server must take syncs with and without the field.
* installer: take one child off a machine that has several; the uninstaller is
  all or nothing.
* monitor: rewrite in C#, as a Windows service with a signed installer.
* monitor: restricted internet instead of shutdown when the time is up, by a
  firewall rule for the child's account that allows only a whitelist.
* server: several devices for one child, sharing one budget. Through the existing
  grants: one device's use becomes a negative grant for the others, so the
  monitor does not change.
* monitor: restrict time after repeated shutdowns / restarts.

## Open questions

* monitor: child can change the time zone.
* installer: tighten the rights on the shared folder. The child has Modify on
  all of `EnoughyShared\<child>`, where SYSTEM writes too, but needs to write
  only `extra_time.txt`: read on the folder, write without delete on that file
  should do. Not tried; needs the installer run again on installed PCs.
