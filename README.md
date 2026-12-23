# Screen time limit for a child's Windows PC

A daily screen-time limit, a range of allowed hours, and a way to grant extra time.
No Microsoft account. Two modes: dashboard mode, with a web page for the parent, or
offline mode, where nothing leaves the child's machine.

Simpler to set up than Microsoft Family Safety, simple rules -- no kid surveillance.

## Setup on the child's machine

1. Download `enoughy-setup.exe` from the latest release,
   https://github.com/franp9am/enoughy/releases/latest, and run it. It asks for
   administrator rights, which local account is the child's, for the setup code of
   dashboard mode, which the parent's server shows after you add the child there, or
   for offline mode without one, and for the daily limit and the night time;
   a reinstall shows the values in force. The child's account must not be an
   administrator: when it is, the installer offers to make it a standard user, and on
   a machine where it is the only account it first creates an administrator account
   named `parent` for you, with a password you choose. Time on any other account is not
   counted, so every other account on the computer needs a password the child does not
   know. Run the installer again and pick another account to add a second child.
2. Reboot. The monitor runs from boot, the widget with the time left appears when the
   child logs in.

An install in offline mode prints the address of the codes page at the
end, see Extra time. A reinstall keeps the secret behind it.

To remove everything, uninstall enoughy in Apps & Features. That removes the tasks,
the folders and the usage history.

### Optional: a stronger lock

For a child who knows computers, two more steps on the machine itself make the limit
hard to get around:

* a BIOS password, so the machine cannot be booted from another device;
* BitLocker disk encryption, so the drive cannot be read in another machine.

## Settings

Five settings, in `C:\ProgramData\Enoughy\data\<child>\settings.json`:

```json
{
  "DAILY_LIMIT_SECONDS": 3600,
  "MAX_CARRYOVER_SECONDS": 18000,
  "ALLOWED_HOURS": ["6:00", "21:00"],
  "DAILY_LIMIT_OVERRIDES": {"mon": 1800, "sat": 7200},
  "ALLOWED_HOURS_OVERRIDES": {"fri": ["6:00", "23:00"], "sat": ["8:00", "23:00"]}
}
```

One hour a day, but half an hour on Mondays and two on Saturdays, usable from 6:00 until
21:00, except until 23:00 on Fridays and from 8:00 until 23:00 on Saturdays; unused time
is carried over to the next day, but never more than five hours of it.

* `ALLOWED_HOURS` is when the day starts and when the night starts. At the second time
  the machine shuts down: `["6:00", "22:00"]` keeps it up until 22:00. Any minute goes,
  as in `["6:30", "20:10"]`; `null` is no night at all.
* The two overrides take the days `mon` to `sun`; `{}` means every day is the same.
* A `MAX_CARRYOVER_SECONDS` of `null` carries everything over, with no cap; `0` carries
  nothing over.
* Five minutes before the night the child sees a message; before the time runs out
  there is none, the widget turns red instead.

The setup asks for the first and the third. Edit that file for the rest, or in
dashboard mode set the values on the parent's page. A value that is missing or
out of range falls back to its default, so a mangled file cannot leave the machine
unrestricted.

## Extra time

In dashboard mode, grant the time on the parent's page and ignore the codes
altogether. In offline mode, the codes are how the child gets more time.

### Dashboard mode

The parent enters minutes on the web page and the monitor picks them up within about a
minute, or when the machine is next turned on. Negative minutes take time away, and
never outlive the day. For a longer evening, set a later night in the settings there.

### Offline mode

The parent makes a code on their own machine and the child types it in.

Once: open the address the install printed, https://enoughy.com/extra-time-codes
with the child and the secret after `#`, on the parent's phone or machine and bookmark
it. The page makes the codes in the browser and sends nothing anywhere; a second
parent gets the same bookmark, and `+` adds a child with the secret from its install.

Then, each time, the page makes one of two codes:

* **Extra time:** pick the minutes and get a code such as `60:a184`. It works once, on
  the day it was made. The same day and minutes always give the same code, so for a
  second one change the minutes.
* **No night:** the machine stays up until midnight on that one date, and the daily
  limit still counts. It works any number of times that day, and on that day only.

The child opens "Extra time" -- by typing "extra" in the Start menu, or among the apps
on Linux -- and pastes the code; the monitor picks it up within a minute and says so.

## On Linux (very experimental)

A first version, for those who want to try it: expect rough edges, and tell me what
breaks. Tried on Fedora and Ubuntu with GNOME, and on Fedora with Hyprland. Needs
systemd and a desktop that shows notifications. In a terminal, from an administrator's
account:

    sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/franp9am/enoughy/main/linux/get.sh)" - main

It asks which account is the child's, for the setup code of dashboard mode or for
offline mode without one, and for the daily limit and the night time. No reboot is
needed; the widget with the time left appears when the child next logs in. Run it again
to change the answers or to add a second child.

What differs from Windows:

* A locked screen does not count, as on Windows, but it looks different: within a minute
  of locking, the login screen comes up, and the child logs in there to go on. Programs
  keep running meanwhile. Where the computer has no login screen, or the desktop does not
  say when it is locked, a locked screen counts as time; the child then logs out or puts
  the computer to sleep to pause it.
* The settings are in `/var/lib/enoughy/data/<child>/settings.json`, which only root
  can open.

As on Windows, the child's account should not be an administrator, who could switch the
limit off; the setup warns when it is, and shows the command that makes it a standard
one. Time on any other account is not counted, so every other account needs a password
the child does not know.

To remove everything, the usage history too: `sudo /opt/enoughy/uninstall.sh`.

## License

Copyright (c) 2026 Peter Franek. GNU AGPL v3 or later -- see `LICENSE`.
Use it, change it, sell it; if you distribute a modified version or run
one as a service, publish its source under the same license.
