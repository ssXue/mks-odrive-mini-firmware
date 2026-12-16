# MKS ODrive MINI firmware

This fork targets the MKS ODrive MINI single-power-stage board with the v3.6-56V build configuration.
Download the MINI application, checksums and matching CAN database from the
[0.5.8 release](https://github.com/ssXue/mks-odrive-mini-firmware/releases/tag/mks-fw-v0.5.8).
Install the [MINI Python tools](tools/README.md) with
`python -m pip install odrive-eha==0.5.8`. Use `odrivetool-eha` and `import odrive_eha`.
The legacy `odrive==0.5.1.post0` and `odrivetool` can stay installed in the same
environment. For offline installation, choose a wheel for your platform from
the [0.5.8 tools release](https://github.com/ssXue/mks-odrive-mini-firmware/releases/tag/odrive-eha-v0.5.8).
The archived `odrive-0.5.8-py3-none-any.whl` on the firmware release replaces the
legacy tools. If you installed it, follow the [migration instructions](tools/README.md#install-alongside-the-legacy-tools).
Back up the configuration before upgrading and supply the local MINI HEX to
`odrivetool-eha dfu <file.hex>`. See the [backup and restore instructions](tools/README.md#use-the-mini-tools).
See the [release notes](CHANGELOG.md) and the [CAN watchdog and fault snapshot](docs/can-protocol.rst#mini-057-watchdog-and-fault-snapshot).

### MINI axis1

The MINI runs its motor control loop and CANSimple node on `axis0`. By default
`axis1` stays idle, with its encoder sampling and axis thread disabled. The
`axis1` Fibre object and saved settings are still available. Any
`axis1.requested_state` other than idle raises `ERROR_INVALID_STATE` on `axis1`;
the next idle request or `clear_errors()` removes it. Hosts that monitor CAN
heartbeats should use the node ID configured on `axis0`.

The firmware enables the second encoder at boot when `axis0.controller.config.load_encoder_axis`
is 1, or when `axis0` uses mirror input mode with `axis_to_mirror` set to 1.
The mirror source supplies position and velocity, with zero torque feedforward.
To read a standalone second encoder over Fibre, set the following in `odrivetool-eha`
after configuring its sensor type and pins.

```python
odrv0.config.enable_axis1_encoder = True
odrv0.save_configuration()
```

Saving reboots the MINI. It selects the encoder inputs during that boot.
To stop sampling the second encoder, clear the flag and any load or mirror
selection that uses it, then save again. A configured SPI encoder's chip select
is driven inactive once at startup so the gate driver can share the bus.

This project is all about accurately driving brushless motors, for cheap. The aim is to make it possible to use inexpensive brushless motors in high performance robotics projects, like [this](https://www.youtube.com/watch?v=WT4E5nb3KtY).

| Branch | Build Status |
|--------|--------------|
| master | [![Build Status](https://travis-ci.org/madcowswe/ODrive.png?branch=master)](https://travis-ci.org/madcowswe/ODrive) |
| devel  | [![Build Status](https://travis-ci.org/madcowswe/ODrive.png?branch=devel)](https://travis-ci.org/madcowswe/ODrive) |

[![MINI Python tools](https://github.com/ssXue/mks-odrive-mini-firmware/actions/workflows/python-tools.yml/badge.svg)](https://github.com/ssXue/mks-odrive-mini-firmware/actions/workflows/python-tools.yml)

Please refer to the [Developer Guide](https://docs.odriverobotics.com/v/latest/developer-guide.html#) to get started with ODrive firmware development.


### Repository Structure
 * **Firmware**: ODrive firmware
 * **tools**: Python library & tools
 * **docs**: Documentation

### Other Resources

 * [Main Website](https://www.odriverobotics.com/)
 * [User Guide](https://docs.odriverobotics.com/)
 * [Forum](https://discourse.odriverobotics.com/)
 * [Chat](https://discourse.odriverobotics.com/t/come-chat-with-us/281)
