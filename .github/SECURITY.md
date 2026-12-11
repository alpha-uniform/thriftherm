# Security

Thriftherm runs inside Home Assistant, opens no network connection of its own and sends nothing anywhere. It writes to
a boiler (over ebusd, the `SetMode` message only), to thermostats, radiator valves and a heat pump through Home
Assistant services.

## Reporting a problem

Please report a security problem privately, not in a public issue: use **Security → Report a vulnerability** of this
repository (GitHub private vulnerability reporting). Say which version you run, what happens and how to reproduce it.
You get an answer as soon as time allows; this is a spare-time project.

A problem counts as a security problem here when Thriftherm
- writes something to a device it should not write (anything but what the documentation names),
- can be made to do so by somebody without administrator rights in Home Assistant,
- shows text from an entity or a name unescaped in the dashboard card,
- or leaks data from Home Assistant to somewhere outside.

Heating that is merely wrong (too warm, too cold, too many burner starts) is a bug: please open a normal issue.

## Supported versions

Only the latest release gets fixes.
