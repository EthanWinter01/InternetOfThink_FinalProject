"""MPU6050 accelerometer/gyro over I2C (address 0x68), shared bus with the
VL53L1X (0x29 — no conflict). Register map and init sequence are carried
over verbatim from the team's own lab2_2.py, which is already proven
working on this exact Pi.

Mounted ON the rotating camera plane, so besides vibration it measures the
plane's real tilt (tilt_deg), which the gateway compares against the angle
the MG90S servo was told to go to.

Wiring: VCC -> pin 17 (3.3V)   SDA -> pin 3   SCL -> pin 5   GND -> pin 6
"""
from __future__ import annotations
import math

DEV_ADDR = 0x68
PWR_MGMT_1 = 0x6B
SMPLRT_DIV = 0x19
CONFIG = 0x1A
GYRO_CONFIG = 0x1B
INT_ENABLE = 0x38
ACCEL_XOUT_H = 0x3B
ACCEL_YOUT_H = 0x3D
ACCEL_ZOUT_H = 0x3F
GYRO_XOUT_H = 0x43
GYRO_YOUT_H = 0x45
GYRO_ZOUT_H = 0x47


# The rotation plane -> (numerator axis, denominator axis) of the angle's atan2.
_TILT_PLANES = {"xz": ("ax", "az"), "yz": ("ay", "az"), "xy": ("ay", "ax")}
_TILT_ALIASES = {"x": "xz", "y": "yz"}


def wrap180(deg: float) -> float:
    """Fold an angle into -180..180."""
    return (deg + 180.0) % 360.0 - 180.0


class MPU6050Sensor:
    def __init__(self, bus_id: int = 1):
        import smbus2

        self._bus = smbus2.SMBus(bus_id)
        self._bus.write_byte_data(DEV_ADDR, SMPLRT_DIV, 7)
        self._bus.write_byte_data(DEV_ADDR, PWR_MGMT_1, 1)
        self._bus.write_byte_data(DEV_ADDR, CONFIG, 0)
        self._bus.write_byte_data(DEV_ADDR, GYRO_CONFIG, 24)
        self._bus.write_byte_data(DEV_ADDR, INT_ENABLE, 1)

    @staticmethod
    def _to_signed16(value: int) -> int:
        return value - 65536 if value >= 32768 else value

    def read(self) -> dict:
        # One 14-byte block read (ACCEL_XOUT_H..GYRO_ZOUT_H are contiguous)
        # instead of 6 separate two-byte reads — the separate-read version
        # can tear (high byte from one sample, low byte from the next),
        # which shows up as occasional spikes large enough to trip a
        # vibration/tamper threshold on a perfectly still enclosure.
        data = self._bus.read_i2c_block_data(DEV_ADDR, ACCEL_XOUT_H, 14)
        ax_raw, ay_raw, az_raw, _temp, gx_raw, gy_raw, gz_raw = (
            self._to_signed16((data[i] << 8) | data[i + 1]) for i in range(0, 14, 2)
        )
        # GYRO_CONFIG=24 (0b11000) selects the +-2000 deg/s range, whose
        # sensitivity is 16.4 LSB per deg/s — NOT the +-250 deg/s value
        # of 131 that an earlier version of this file divided by.
        return {
            "ax": ax_raw / 16384.0, "ay": ay_raw / 16384.0, "az": az_raw / 16384.0,
            "gx": gx_raw / 16.4, "gy": gy_raw / 16.4, "gz": gz_raw / 16.4,
        }

    def tilt_deg(self, reading: dict | None = None, axis: str = "xz", offset_deg: float = 0.0,
                 sign: float = 1.0) -> float:
        """How far the camera plane has rotated, from gravity alone.

        A rigid plane turning about one axis swings the gravity vector around in
        the plane perpendicular to that axis, so the rotation angle is atan2 of
        the two accelerometer components lying in it. WHICH two depends on how
        the MPU6050 is screwed on: "xz", "yz" or "xy" (legacy "x"/"y" mean
        xz/yz). Using atan2 of two components, rather than one axis against the
        other two, keeps it linear however the board is mounted — even on its
        side, where the old formula compressed the angle. The result is
        wrapped to -180..180, then sign and offset make level read 0.
        Static-accurate to about a degree; noisy while the plane is moving, which
        is exactly when it isn't used."""
        r = reading or self.read()
        num, den = _TILT_PLANES[_TILT_ALIASES.get(axis, axis)]
        return wrap180(sign * math.degrees(math.atan2(r[num], r[den])) + offset_deg)

    def vibration_magnitude(self, reading: dict | None = None) -> float:
        """abs(total accel vector - 1g) — 0 when at rest, rising with any
        knock or forced movement of the enclosure. Same formula as the
        team's lab2_3 shake detector."""
        r = reading or self.read()
        total = math.sqrt(r["ax"] ** 2 + r["ay"] ** 2 + r["az"] ** 2)
        return abs(total - 1.0)
