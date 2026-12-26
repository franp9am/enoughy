# TODO

## Next

* monitor: lock the account instead of shutting down. When the time is up or
  the night begins, disable the child's account and log them off; a grant, the
  day or midnight enables it again, so a restart gains nothing. The monitor
  syncs for a child it logged off, the startup enables an account allowed again,
  the uninstall enables it. First on the VM: Home, and a child with a Microsoft
  account. Unlike today, a monitor that breaks leaves the child locked out.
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
* server: a feedback page linked from the dashboard, with a link to rate enoughy
  on AlternativeTo.
* monitor: its own time zone, since a child can change the Windows one to skip
  the night or get another day. Taken from Windows at the first start that
  finds none stored; from then on local time is UTC in that zone. No `tzlocal`
  or `tzdata`: ask Windows through `ctypes`. Changing it from the dashboard
  comes later.

## Linux

* test more: other desktops and login screens, and a real machine, since the VM
  cannot sleep.
* at the next release: `- main` off the end of the install command, in the README
  and in `server/app.py`, which then installs the release. Until then a Linux
  setup takes the branch, for the setup's line against Hyprland's second password.

## Later

* monitor and server: if the reports show downloads from GitHub failing, the
  updater fetches the release from enoughy.com by Python, as the sync does, and
  no longer from GitHub: one path for both modes. Same host, root certificate
  and program as the sync, which works wherever a child shows up; the signature
  keeps it safe. The server fetches each release from GitHub and checks its
  signature before serving it. The manual's sentence on updates in offline mode
  changes with it, and there the root certificate is not proven by a sync.
* monitor: if the reports show the update failing after the download, the zip
  and what was unpacked are kept and the next run checks the zip's signature,
  compares the unpacked files with it and renames again, a few times before it
  reports and waits for tomorrow; unpacking afresh would bring the scanner back.
* installer: at the end, one sync by the bundled Python, with an error if it
  fails, for example a firewall blocking python.exe.
* installer and server: never create a "parent" account -- if the PC has
  another account, offer to make it the administrator and the child a standard
  user; if the child's is the only account, leave it administrator and keep a
  strong warning, on the setup and (reported through the sync) on the
  dashboard, that the child can then switch the limits off.
* server and monitor: a "No night today" button on the dashboard, sent through
  the sync like a grant and pinned to the parent's date, so one delivered after
  midnight expires. Monitor release and server deploy go together.
* server: the child's time zone on the dashboard, for a family that travels or
  moves. Until then the night and the day's reset stay at home time.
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

* installer: tighten the rights on the shared folder. The child has Modify on
  all of `EnoughyShared\<child>`, where SYSTEM writes too, but needs to write
  only `extra_time.txt`: read on the folder, write without delete on that file
  should do. Not tried; needs the installer run again on installed PCs.
* android: enoughy as device owner, installed by a QR code at first setup.
  Only sensible for new phones (needs a factory reset) and as one budget shared
  with the PC. 