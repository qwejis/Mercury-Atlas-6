import krpc
import time
TARGET_APOAPSIS = 80000
TARGET_PERIAPSIS = 70000
STAGE2_FUEL_LIMIT = 0.3
STAGE2_MIN_ALTITUDE = 20000
DEORBIT_PERIAPSIS = 30000
PARACHUTE_ALTITUDE = 5000
HEADING = 90
MAX_ASCENT_TIME = 900
MAX_CIRCULARIZATION_TIME = 1200
MAX_DEORBIT_TIME = 1800
PARACHUTE_WAIT_TIMEOUT = 180
DEORBIT_THROTTLE = 1.0
UPDATE_INTERVAL = 1.0

def main():
    print('Начало полёта')
    conn = None
    vessel = None
    body = None
    try:
        conn = krpc.connect(name='Mercury Atlas 6 Autopilot')
        sc = conn.space_center
        vessel = sc.active_vessel
        body = vessel.orbit.body
        control = vessel.control
        autopilot = vessel.auto_pilot

        def altitude():
            return vessel.flight(body.reference_frame).mean_altitude

        def apoapsis():
            return vessel.orbit.apoapsis_altitude

        def periapsis():
            return vessel.orbit.periapsis_altitude

        def resource_totals(resource_name, tank_name=None):
            current = maximum = 0.0
            for part in vessel.parts.all:
                if tank_name and tank_name.lower() not in part.title.lower():
                    continue
                for resource in part.resources.all:
                    if resource.name == resource_name:
                        current += resource.amount
                        maximum += resource.max
            return (current, maximum)

        def tank_fuel(tank_name):
            lf, lf_max = resource_totals('LiquidFuel', tank_name)
            ox, ox_max = resource_totals('Oxidizer', tank_name)
            total = lf_max + ox_max
            return (lf + ox) / total if total else 0.0

        def point_along_velocity(reverse=False):
            velocity = vessel.velocity(body.non_rotating_reference_frame)
            if reverse:
                velocity = tuple((-component for component in velocity))
            autopilot.reference_frame = body.non_rotating_reference_frame
            autopilot.target_direction = velocity
            autopilot.engaged = True
            autopilot.wait()

        def activate_stage():
            control.activate_next_stage()
            time.sleep(2)

        def stop_engine():
            control.throttle = 0.0

        def pitch_for_height(height):
            if height < 1000:
                return 90
            if height < 5000:
                return 90 - (height - 1000) * 10 / 4000
            if height < 10000:
                return 80 - (height - 5000) * 20 / 5000
            if height < 20000:
                return 60 - (height - 10000) * 35 / 10000
            if height < 30000:
                return 25 - (height - 20000) * 20 / 10000
            if height < 40000:
                return 5 - (height - 30000) * 5 / 10000
            return 0
        autopilot.reference_frame = vessel.surface_reference_frame
        autopilot.target_pitch_and_heading(90, HEADING)
        autopilot.engaged = True
        control.throttle = 1.0
        activate_stage()
        ascent_start = time.time()
        stage2_activated = False
        while time.time() - ascent_start < MAX_ASCENT_TIME:
            height = altitude()
            fuel = tank_fuel('FL-TX900')
            autopilot.target_pitch_and_heading(pitch_for_height(height), HEADING)
            if not stage2_activated and fuel <= STAGE2_FUEL_LIMIT and (height >= STAGE2_MIN_ALTITUDE) and (control.current_stage == 3):
                stop_engine()
                activate_stage()
                stage2_activated = True
                control.throttle = 1.0
            if apoapsis() >= TARGET_APOAPSIS:
                stop_engine()
                break
            time.sleep(UPDATE_INTERVAL)
        else:
            raise RuntimeError('Не удалось достичь целевого апогея.')
        stop_engine()
        while vessel.orbit.time_to_apoapsis > 3:
            time.sleep(1)
        point_along_velocity()
        control.throttle = 1.0
        circularization_start = time.time()
        while time.time() - circularization_start < MAX_CIRCULARIZATION_TIME:
            peri = periapsis()
            if peri >= TARGET_PERIAPSIS:
                break
            control.throttle = 0.15 if peri >= 65000 else 0.5 if peri >= 50000 else 1.0
            time.sleep(UPDATE_INTERVAL)
        stop_engine()
        autopilot.engaged = False
        if periapsis() < 0:
            raise RuntimeError('Перигей отрицательный: устойчивая орбита не получена.')
        stop_engine()
        autopilot.engaged = False
        activate_stage()
        orbital_period = vessel.orbit.period
        target_ut = sc.ut + orbital_period * 3
        sc.warp_to(target_ut)
        point_along_velocity(reverse=True)
        control.throttle = DEORBIT_THROTTLE
        deorbit_start = time.time()
        while time.time() - deorbit_start < MAX_DEORBIT_TIME:
            peri = periapsis()
            if peri <= DEORBIT_PERIAPSIS:
                break
            time.sleep(UPDATE_INTERVAL)
        else:
            raise RuntimeError('Не удалось выполнить торможение.')
        stop_engine()
        autopilot.engaged = False
        while altitude() > PARACHUTE_ALTITUDE:
            time.sleep(1)
        parachutes = list(vessel.parts.parachutes)
        if not parachutes:
            raise RuntimeError('На активном корабле не найдены парашюты. Проверь, что активна именно капсула.')
        parachute_start = time.time()
        deployed_count = 0
        while time.time() - parachute_start < PARACHUTE_WAIT_TIMEOUT:
            deployed_count = 0
            for chute in parachutes:
                if chute.deployed:
                    deployed_count += 1
                elif chute.safe_state == sc.ParachuteSafeState.safe:
                    chute.deploy()
                    time.sleep(1)
            if deployed_count == len(parachutes):
                break
            time.sleep(1)
        stop_engine()
        autopilot.engaged = False
        while vessel.situation not in (sc.VesselSituation.landed, sc.VesselSituation.splashed):
            time.sleep(2)
    except:
        pass
    finally:
        if conn is not None:
            try:
                vessel.control.throttle = 0.0
                vessel.auto_pilot.engaged = False
            except:
                pass
            try:
                conn.close()
            except:
                pass
        print('Конец полёта')
if __name__ == '__main__':
    main()
