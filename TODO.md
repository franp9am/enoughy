# TODO

## Next

* server: test against the reports of all released monitor versions, since it
  has to stay compatible with every one still installed (see `DEVELOPING.md`).
* monitor: drop the rule that the window is at least an hour, in
  `is_hours_window`; the page's own check, night after day, is enough. Until
  the release a shorter window comes back refused.
* server: Open Graph tags on both front pages, so a shared link has a picture
  and our own text: `og:title`, `og:description`, `og:url` and `og:image` (full
  address; `server/static/hero.jpg` exists).
* server: `noindex` on `/login`, `/register` and `/extra-time-codes`, as a meta
  tag, not in `robots.txt`: a crawler must be able to read it. `/login` and
  `/register` also need their own titles.
* server: HEAD on the public pages returns 405, and link previews and uptime
  checkers send it. Add it route by route, not by a middleware: `/logout` is a
  GET that deletes the session.
* server: verify the Czech page for Seznam. Add the site in Seznam's webmaster
  tools, copy the `seznam-wmt` meta tag it gives, put it next to the Google one
  in `server/templates/landing_cs.html`, deploy, and confirm there.
* server: a parent changes their own password on the page; until then
  `set_password.py` by the maintainer.
* server: a second parent joins the family by an invite link from the first
  parent's page.

## Later

* server and monitor: a "No night today" button on the dashboard, sent through
  the sync like a grant and pinned to the parent's date, so one delivered after
  midnight expires. Monitor release and server deploy go together.
* server: HSTS header, one line in nginx, outside the repo. Start with a day
  (`max-age=86400`) and raise it to a year later, since browsers remember it.
* monitor: a window whose night starts before its day starts, `["5:00", "1:00"]`,
  is a day that runs past midnight. The daily limit still resets at 0:00.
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
