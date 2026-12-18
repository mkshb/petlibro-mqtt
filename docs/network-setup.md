# Network setup

The integration only sees a device that talks to the MQTT broker Home
Assistant uses. Out of the box a PETLIBRO device talks to the PETLIBRO cloud
instead. This page explains the one-time change in your network that makes it
talk to your broker, and how to check it.

The short version as a 90-second video (no sound):

https://github.com/user-attachments/assets/e8e56f83-89ca-4153-a046-c6c59aaee765

## What has to happen

1. The device connects to `mqtt.us.petlibro.com`. The Luma tries **TLS on
   port 8883** first and **falls back to plain MQTT on port 1883** if 8883
   does not answer. The Dockstream 2 Cordless fountain uses plain MQTT on
   1883 right away; blocking 8883 does no harm there and keeps a later
   firmware on 1883 should it ever try TLS.
2. So the router must:
   - **block TCP port 8883** from the device (reject is best: the device then
     falls back at once), and
   - **redirect TCP port 1883** from the device to your MQTT broker
     (destination NAT).
3. Everything else stays open. The app needs the device's internet access:
   for its live view, the photos of the visits and the device's log uploads.
   Home Assistant's camera does not (see point 5). Blocking the device
   completely is not tested.
4. Your broker must accept the device's login (see
   [Device login](#device-login)).
5. For the camera, Home Assistant connects to the device directly in your
   network: **UDP port 32761**, from Home Assistant to the device. It makes no
   cloud call and needs no PETLIBRO account.

Why not just a DNS entry? The device asks hard-coded public DNS servers
(`8.8.8.8`, `1.1.1.1`, `114.114.114.114`) besides the one from DHCP, so a local
DNS override is often bypassed. A redirect by source address in the router
always works.

Before you start:

- Give the device a **fixed IP address** (DHCP reservation). The rules below
  use it, and so does the camera (option "Device address (camera)").
- Note the IP address of your MQTT broker (for the Mosquitto add-on: the
  address of Home Assistant).
- If the device and the broker are in the **same network** (same subnet), the
  redirect also needs a **masquerade (source NAT)** rule. Otherwise the broker
  answers the device directly, the device does not accept the answer, and the
  connection never comes up. If they are in different networks (e.g. an IoT
  VLAN and a server network), you do not need it.

In the examples: device `192.168.1.50`, broker `192.168.1.10`.

**Several devices.** The rules are the same for every PETLIBRO device. Repeat
them per device, or use an address group / list (UniFi: IP group, OpenWrt:
`ipset`, OPNsense/pfSense: alias, MikroTik: address list) as the source.
Devices of the same model on one PETLIBRO account log in with the same user
name and password (seen with two Lumas); only their client id, the serial
number, differs. Another model has a login of its own (the fountain does).
The broker needs each login once.

## Router recipes

The setup was developed on UniFi. The other recipes follow the vendors'
documentation and are not tested yet. Please report what worked for you.

### UniFi (zone-based firewall, Network 9 or later)

Checked against a working setup on a UDM Pro with Network 11.1. Menu names
change between versions; the rule types and fields below are what matters.

1. **Fixed IP for the device**: Client Devices → the device → Settings →
   Fixed IP Address. The two rules below match the device by its IP address.
2. **Block 8883** – a *firewall policy*:
   - source zone *Internal*, source: IP address of the device;
   - destination zone *External*, destination: any, port `8883`;
   - protocol: TCP (or All);
   - action: **Reject**.
3. **Redirect 1883** – a *NAT rule* of type **Destination NAT**:
   - interface: the network (VLAN) the device is in;
   - protocol: TCP;
   - source: IP address of the device;
   - destination: any address, port `1883`;
   - translated IP: the broker, translated port `1883`.
4. **Forwarding**: the redirected traffic must be allowed from the device's
   network to the broker's network. Between networks in the *Internal* zone
   that is the default; if you block traffic out of the device's VLAN, allow
   TCP 1883 from the device to the broker above that block.
5. **Masquerade** is only needed if the device and the broker are in the same
   network. In the checked setup they are not (device in an appliance VLAN,
   broker in a server VLAN), so there is no masquerade rule.
6. **Camera**: Home Assistant must reach the device on UDP 32761. Between
   networks in the *Internal* zone that is the default, and the checked setup
   needs no rule for it. If you block traffic into the device's VLAN, allow
   UDP 32761 from Home Assistant to the device; the answers come back on the
   same connection.

The firewall policy shows a hit counter: every time the device connects, it
tries 8883 first, so the counter grows with each reconnect (switching the
policy off and on resets it).

### OpenWrt (firewall4)

In `/etc/config/firewall`, then `service firewall restart`:

```
config redirect
	option name 'PETLIBRO MQTT to local broker'
	option target 'DNAT'
	option src 'lan'
	option src_ip '192.168.1.50'
	option src_dport '1883'
	option dest 'lan'
	option dest_ip '192.168.1.10'
	option dest_port '1883'
	option proto 'tcp'

config rule
	option name 'PETLIBRO no MQTT over TLS'
	option src 'lan'
	option src_ip '192.168.1.50'
	option dest 'wan'
	option dest_port '8883'
	option proto 'tcp'
	option target 'REJECT'

# Only if device and broker are in the same subnet:
config nat
	option name 'PETLIBRO MQTT masquerade'
	option src 'lan'
	option src_ip '192.168.1.50'
	option dest_ip '192.168.1.10'
	option dest_port '1883'
	option proto 'tcp'
	option target 'MASQUERADE'
```

### OPNsense / pfSense

1. Firewall → NAT → Port Forward, interface of the device's network:
   protocol TCP, source the device, destination any, destination port 1883,
   redirect target the broker, port 1883.
2. Firewall → Rules → (device's network): **reject** TCP from the device to
   any, port 8883. Put it above the rules that allow traffic.
3. Same subnet: Firewall → NAT → Outbound (hybrid mode): a rule on the
   device's interface, source the device, destination the broker port 1883,
   translation *interface address*.

### MikroTik (RouterOS)

```
/ip firewall nat add chain=dstnat src-address=192.168.1.50 protocol=tcp \
    dst-port=1883 action=dst-nat to-addresses=192.168.1.10 to-ports=1883
/ip firewall filter add chain=forward src-address=192.168.1.50 protocol=tcp \
    dst-port=8883 action=reject reject-with=tcp-reset place-before=0
# Only if device and broker are in the same subnet:
/ip firewall nat add chain=srcnat src-address=192.168.1.50 \
    dst-address=192.168.1.10 protocol=tcp dst-port=1883 action=masquerade
```

### Linux router (iptables)

```
iptables -t nat -A PREROUTING -s 192.168.1.50 -p tcp --dport 1883 \
    -j DNAT --to-destination 192.168.1.10:1883
iptables -I FORWARD -s 192.168.1.50 -p tcp --dport 8883 \
    -j REJECT --reject-with tcp-reset
# Only if device and broker are in the same subnet:
iptables -t nat -A POSTROUTING -s 192.168.1.50 -d 192.168.1.10 -p tcp \
    --dport 1883 -j MASQUERADE
```

### Routers without destination NAT (e.g. FRITZ!Box)

A FRITZ!Box can block port 8883 for one device (access profile with a
blocked network application), but it cannot redirect the device's traffic to
another address in your network. Options:

- a separate access point or travel router running OpenWrt, only for the
  PETLIBRO device, with the OpenWrt rules above;
- a router or firewall that supports destination NAT between the FRITZ!Box
  and your network.

Other routers: the camera needs no NAT, only that Home Assistant may send UDP
to port 32761 of the device (and receive the answers). Within one network
that always works.

## Device login

The device logs in to the broker with a user name and password (the same
ones it uses for the cloud). Devices of the same model on one account share
them. The broker has to know them, and the integration's cloud relay needs
them too.

**Getting them.** They are not shown in the app. The integration can capture
them: Settings → Devices & services → Add integration → PETLIBRO MQTT →
*Capture the device's login*.

1. Home Assistant listens on a port of its own (default 18830).
2. Point the router's redirect for the device (TCP 1883) at Home Assistant
   and that port for a moment, instead of at the broker. Keep 8883 blocked.
3. Wait for the device to connect again; if it does not within a minute,
   switch it off and on (see "When changes take effect").
4. The device logs in; Home Assistant shows the serial number, model, user
   name and password, and saves them with the device (also for the cloud
   relay). It waits up to 10 minutes. For a device with a camera it suggests
   the camera address: the address the device connected from. If something
   on the way changes the sender (a masquerade, a container's port forward),
   that is not the device: enter its own address.
5. Add the login to the broker (below), unless another device of the same
   model on your account already brought it, and point the redirect back at
   the broker. The device connects to the broker again (if not, switch it off
   and on).

Home Assistant in a container: the port must be reachable from the device
(host network, or a published port). As an alternative,
`tools/luma_capture_proxy.py` runs on any machine and forwards to the cloud
while it captures.

**Mosquitto add-on (Home Assistant OS).** Add the login under
Settings → Add-ons → Mosquitto broker → Configuration → Logins:

```yaml
logins:
  - username: <device user name>
    password: <device password>
```

## Broker access rights (ACLs)

Without ACLs every broker user may read and write every topic. Then any
client on your broker can read the device's state and send it commands. With
the cloud relay on it can even talk to the PETLIBRO cloud as the device: the
relay passes the device's own `…/device/+/post` topics up to the cloud, as
they arrive on your broker. So give each device only its own topics.

What the parts need (`<model>` is `PLLB001` for the Luma, `<serial>` the
serial number, both shown in the integration):

| Who | Writes | Reads |
|---|---|---|
| The device | `dl/<model>/<serial>/device/+/post` | `dl/<model>/<serial>/device/+/sub`, `dl/<model>/device/broadcast/sub` |
| Home Assistant (integration and relay) | `dl/+/+/device/+/sub`, `dl/+/device/broadcast/sub` | `dl/#` |

Bind the rights to the device's **user name**, not to its client id. A
`pattern … %c` rule (`%c` = client id) holds for every user of the broker,
and a client picks its client id itself: any user could log in with a
device's serial number as client id and get that device's topics.

Devices that share a login (same model, same account) share its block: list
the serial number of each. The broker cannot keep them apart, because
whoever has the login can log in with either serial number as client id;
the PETLIBRO cloud takes the same login from both devices, too.

**Your own Mosquitto.** In the file named by `acl_file`:

```
# One block per device login, with the serial number of each device
# that uses it (a second Luma on the same account: one more line).
user <device user name>
topic readwrite dl/PLLB001/<serial>/#
topic readwrite dl/PLLB001/<serial of the second Luma>/#
topic read dl/PLLB001/device/broadcast/sub

# Home Assistant's broker user.
user <home assistant user>
topic read dl/#
topic write dl/+/+/device/+/sub
topic write dl/+/device/broadcast/sub
```

`readwrite dl/PLLB001/<serial>/#` is the same range of topics as the
`pattern readwrite dl/+/%c/#` this guide named before, which was tested with
a Luma; only the binding to the login is new. Narrower is possible
(`write …/device/+/post`, `read …/device/+/sub`) but not tested: if the device
subscribes to a wider filter than `…/device/+/sub`, the broker refuses the
subscription and commands no longer arrive. If you try it, check that a
command from Home Assistant (for example *Level*) still works.

**Mosquitto add-on (Home Assistant OS).** The add-on has no ACLs unless you
turn them on, and then Home Assistant's own users need full access:

1. In the add-on's configuration set
   ```yaml
   customize:
     active: true
     folder: mosquitto
   ```
2. Create `/share/mosquitto/acl.conf` containing
   `acl_file /share/mosquitto/accesscontrollist`.
3. Create `/share/mosquitto/accesscontrollist`:
   ```
   user addons
   topic readwrite #

   user homeassistant
   topic readwrite #

   user <device user name>
   topic readwrite dl/PLLB001/<serial>/#
   topic read dl/PLLB001/device/broadcast/sub
   ```
   (one `topic readwrite` line per device that shares the login), plus your
   other MQTT users with the topics they need.
4. Restart the add-on.

The users `homeassistant` and `addons` must keep `readwrite #` (the add-on's
documentation says so); the integration uses Home Assistant's MQTT
connection, so it has the rights of `homeassistant`.

**What ACLs do not do.**

- Local MQTT is unencrypted: the local path is the device's fallback to
  plain MQTT on 1883 (whether it would accept your broker's certificate on
  8883 is not known). Anyone who can see the traffic between device and
  broker sees the device's login, its state and the commands. Keep the
  device in a network you control, ideally an IoT network, with no access to
  your other networks beyond the broker. Its internet access is only for the
  app (see [What has to happen](#what-has-to-happen)); the cloud relay runs
  in Home Assistant and does not need it.
- The device's login is the same one it uses for the PETLIBRO cloud. With it,
  someone could connect to the cloud as the device. Treat it like a password:
  do not post it, and remove it from captures (`tools/sanitize_capture.py`).
- Home Assistant's broker user can read and command every PETLIBRO device.
  That is what the integration needs.

## Firmware updates

With the rules in place the device does not get firmware updates: the
integration's cloud relay never passes `device/ota/sub` on, because an
update could remove the plain-MQTT fallback the local setup depends on (the
setup was tested with firmware 1.0.21). If you want an update anyway:

1. Note the firmware shown in Home Assistant (device page).
2. Turn off the device's two router rules (block of 8883, redirect of 1883)
   and power the device off and on, so it connects to the cloud directly.
3. Start the update in the PETLIBRO app and wait until it is done.
4. Turn the rules on again and power the device off and on.
5. Check that it shows up in Home Assistant again. If it does not, the new
   firmware may no longer fall back to plain MQTT: please open an issue with
   the firmware version.

## When changes take effect

The device decides where to connect only when it builds its MQTT connection.
A running connection survives a short Wi-Fi reconnect (same IP address, the
TCP connection stays). Whether it survives a rule change depends on the
router: on UniFi, changing the redirect's target cut the running connection,
and the device connected to the new target by itself within a minute (tested
2026-12-14). If the device does not reconnect, make it: switch it off and on,
or keep it off the network for about three minutes (longer than its 100 s
keepalive), e.g. by blocking it in the router and unblocking it.

## What happens without the rules

Tested on 2026-12-14 with the cloud relay on:

| Rule missing | What the device does | What Home Assistant shows |
|---|---|---|
| Block of 8883 | connects to the cloud directly, encrypted | the cloud relay and the device keep pushing each other out (every few seconds); after the third short connection a repair issue "another connection uses the device"; device offline after 5 minutes (and, by design, a repair issue after 15; not waited for in the test) |
| Redirect of 1883 | 8883 is rejected, falls back to 1883 and reaches the real cloud **unencrypted** | the same |
| Both back | the next reconnect (the relay pushes the device out within seconds) goes to the local broker again, within about 15 seconds | the relay stays connected; the repair issue goes away after 10 minutes of stable connection |

A missing redirect with the block still in place is the worst case: the
device talks to the cloud without encryption. Check both rules together.

## Checking it

1. Right after connecting the device asks for the time, and about every 90
   seconds it sends a heartbeat. Home Assistant shows it as a discovered
   device within seconds (Settings → Devices & services).
2. Not there? Look at the broker log:
   - no connection from the device's IP → the redirect does not work, or port
     8883 is not blocked and the device still talks to the cloud;
   - `not authorised` or `bad user name or password` → the device login is
     missing on the broker;
   - connected but nothing arrives in Home Assistant → the broker user of Home
     Assistant may not read `dl/#`.
3. Settings → Devices & services → MQTT → Configure → *Listen to a topic*
   `dl/#` shows every message the device sends.

## Common problems

| Symptom | Likely cause |
|---|---|
| Device not discovered | Redirect missing or not active; 8883 not blocked; device login missing on the broker |
| Device goes offline after a router update | The rules were lost |
| Device goes offline after some days | Its IP address changed: use a DHCP reservation |
| Camera shows no picture | Device address missing in the options; the device has not restarted since the integration was installed (it reports its camera ID only at start); UDP 32761 from Home Assistant to the device is blocked |
| Commands time out | Home Assistant's broker user may not write to `dl/+/+/device/service/sub` |
| Cloud relay keeps reconnecting, app shows the device offline | Another connection uses the device's serial number: 8883 not blocked (the device talks to the cloud itself) or another bridge is still running |
| App shows the device offline, relay off | Expected: without the relay the cloud does not hear from the device. The app sends one "disconnected" notification, and its live view stops working. The camera in Home Assistant keeps working |
| App still shows the device offline after the relay was switched back on | The app keeps the old state: close and reopen it |
| No pets in Home Assistant | The pet list comes from the cloud: switch the cloud relay on |
