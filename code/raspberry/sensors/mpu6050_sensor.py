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

    def tilt_deg(self, reading: dict | None = None, axis: str = "x", offset_deg: float = 0.0,
                 sign: float = 1.0) -> float:
        """Pitch of the board about the runway axis, from gravity alone:
        atan2(a_axis, sqrt(other two squared)). Static-accurate to about a
        degree, which is all a 0-30 deg camera tilt needs; it's noisy while
        the plane is still moving, which is exactly when we don't use it.
        `axis` is whichever accelerometer axis points along the runway."""
        r = reading or self.read()
        a = r["ax"] if axis == "x" else r["ay"]
        b = r["ay"] if axis == "x" else r["ax"]
        return sign * math.degrees(math.atan2(a, math.sqrt(b ** 2 + r["az"] ** 2))) + offset_deg

    def vibration_magnitude(self, reading: dict | None = None) -> float:
        """abs(total accel vector - 1g) — 0 when at rest, rising with any
        knock or forced movement of the enclosure. Same formula as the
        team's lab2_3 shake detector."""
        r = reading or self.read()
        total = math.sqrt(r["ax"] ** 2 + r["ay"] ** 2 + r["az"] ** 2)
        return abs(total - 1.0)
