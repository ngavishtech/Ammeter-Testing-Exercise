from Ammeters.base_ammeter import AmmeterEmulatorBase
from src.utils.Utils import generate_random_float


class CircutorAmmeter(AmmeterEmulatorBase):
    @property
    def get_current_command(self) -> bytes:
        # Define the command to get the current from CIRCUTOR.
        # Aligned with the documented contract (README). The original value had an extra
        # " -current" suffix, so the documented command was always rejected.
        return b'MEASURE_CIRCUTOR -get_measurement'

    def measure_current(self) -> float:
        num_samples = 10
        time_step = generate_random_float(0.001, 0.01, self.rng)  # Time step (0.001s - 0.01s)
        voltages = [generate_random_float(0.1, 1.0, self.rng) for _ in range(num_samples)]  # Voltage values

        # Note: a real Rogowski coil needs a 1/M (mutual inductance) scale factor; the emulator
        # integrates the raw voltage. Kept as-is on purpose (existing infrastructure).
        current = sum(v * time_step for v in voltages)
        self.log.debug("Rogowski integration: %d samples, dt=%.5f s, V=[%s] -> I=sum(V*dt)=%.6f A",
                       num_samples, time_step, ", ".join(f"{v:.3f}" for v in voltages), current)
        return current
