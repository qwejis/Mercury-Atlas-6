import numpy as np
import matplotlib.pyplot as plt
from scipy.integrate import solve_ivp

R = 600000.0
mu = 3.5316e12
rho0 = 1.225
H = 5000.0
atmosphere_height = 69078.0
rotation_period = 21600.0
Omega = 2 * np.pi / rotation_period

m_start = 117000.0
m_capsule = 1935.0
T1 = 1.63e6
T2 = 270000.0
t_sep = 135.0
t_burn = 303.0
m_sep = 3000.0
m_end = 17000.0

Cd = 0.5
S = 7.3
S_chute = 200.0

h_orbit = 100000.0
delta_v = 80.0
chute_height = 5000.0

dt = 0.5
beta = (m_start - m_sep - m_end) / t_burn


def density(h):
    if h < 0 or h >= atmosphere_height:
        return 0.0
    return rho0 * np.exp(-h / H)


def mass_first(t):
    return m_start - beta * t


def mass_second(t):
    return m_start - beta * t - m_sep


def thrust_angle(t):
    return np.radians(90.0 - 90.0 * t / t_burn)


def equations(t, y, mass, thrust, angle, area):
    r, theta, vr, vtheta = y
    h = r - R

    ur = vr
    utheta = vtheta - Omega * r
    u = np.hypot(ur, utheta)

    drag = 0.5 * density(h) * Cd * area * u**2

    if u > 1e-12:
        drag_r = -(drag / mass) * ur / u
        drag_theta = -(drag / mass) * utheta / u
    else:
        drag_r = 0.0
        drag_theta = 0.0

    dr = vr
    dtheta = vtheta / r
    dvr = (
        vtheta**2 / r
        - mu / r**2
        + thrust / mass * np.sin(angle)
        + drag_r
    )
    dvtheta = (
        -vr * vtheta / r
        + thrust / mass * np.cos(angle)
        + drag_theta
    )

    return [dr, dtheta, dvr, dvtheta]


y0 = [R, 0.0, 0.0, Omega * R]

times1 = np.arange(0.0, t_sep + dt, dt)
times1[-1] = t_sep


def first_stage(t, y):
    return equations(
        t, y, mass_first(t), T1, thrust_angle(t), S
    )


solution1 = solve_ivp(
    first_stage,
    (0.0, t_sep),
    y0,
    t_eval=times1,
    max_step=dt,
    rtol=1e-8,
    atol=1e-8
)

if not solution1.success:
    raise RuntimeError(solution1.message)


times2 = np.arange(t_sep, t_burn + dt, dt)
times2[-1] = t_burn


def second_stage(t, y):
    return equations(
        t, y, mass_second(t), T2, thrust_angle(t), S
    )


solution2 = solve_ivp(
    second_stage,
    (t_sep, t_burn),
    solution1.y[:, -1],
    t_eval=times2,
    max_step=dt,
    rtol=1e-8,
    atol=1e-8
)

if not solution2.success:
    raise RuntimeError(solution2.message)


time_ascent = np.concatenate((solution1.t, solution2.t[1:]))
state_ascent = np.concatenate(
    (solution1.y, solution2.y[:, 1:]),
    axis=1
)
mass_ascent = np.concatenate((
    np.array([mass_first(t) for t in solution1.t]),
    np.array([mass_second(t) for t in solution2.t[1:]])
))


v_orbit = np.sqrt(mu / (R + h_orbit))
orbit_period = 2 * np.pi * np.sqrt((R + h_orbit)**3 / mu)
orbit_duration = 3 * orbit_period

time_orbit_start = t_burn
time_orbit_end = time_orbit_start + orbit_duration

orbit_initial_state = [
    R + h_orbit,
    state_ascent[1, -1],
    0.0,
    v_orbit
]

orbit_times_local = np.linspace(0.0, orbit_duration, 1800)


def orbit_equations(t, y):
    return equations(t, y, m_capsule, 0.0, 0.0, S)


solution_orbit = solve_ivp(
    orbit_equations,
    (0.0, orbit_duration),
    orbit_initial_state,
    t_eval=orbit_times_local,
    max_step=5.0,
    rtol=1e-9,
    atol=1e-9
)

if not solution_orbit.success:
    raise RuntimeError(solution_orbit.message)


deorbit_state = solution_orbit.y[:, -1].copy()
deorbit_state[3] -= delta_v


def descent_equations(t, y):
    area = S if y[0] - R > chute_height else S_chute
    return equations(t, y, m_capsule, 0.0, 0.0, area)


def ground_event(t, y):
    return y[0] - R


ground_event.terminal = True
ground_event.direction = -1

descent_times_local = np.arange(0.0, 10000.0 + dt, dt)

solution_descent = solve_ivp(
    descent_equations,
    (0.0, 10000.0),
    deorbit_state,
    t_eval=descent_times_local,
    events=ground_event,
    max_step=dt,
    rtol=1e-8,
    atol=1e-8
)

if not solution_descent.success:
    raise RuntimeError(solution_descent.message)


time_orbit = time_orbit_start + solution_orbit.t
time_descent = time_orbit_end + solution_descent.t

time_all = np.concatenate((
    time_ascent,
    time_orbit[1:],
    time_descent[1:]
))

state_all = np.concatenate((
    state_ascent,
    solution_orbit.y[:, 1:],
    solution_descent.y[:, 1:]
), axis=1)

speed_all = np.hypot(state_all[2], state_all[3])
height_all = state_all[0] - R

mass_orbit = np.full(len(solution_orbit.t) - 1, m_capsule)
mass_descent = np.full(len(solution_descent.t) - 1, m_capsule)

mass_all = np.concatenate((
    mass_ascent,
    mass_orbit,
    mass_descent
))


plt.figure(figsize=(12, 9))

plt.subplot(3, 1, 1)
plt.plot(time_all, speed_all, label="Скорость", color="blue")
plt.xlabel("Время (с)")
plt.ylabel("Скорость (м/с)")
plt.title("Скорость от времени")
plt.grid()
plt.legend()

plt.subplot(3, 1, 2)
plt.plot(time_all, height_all, label="Высота", color="green")
plt.xlabel("Время (с)")
plt.ylabel("Высота (м)")
plt.title("Высота от времени")
plt.grid()
plt.legend()

plt.subplot(3, 1, 3)
plt.plot(time_all, mass_all, label="Масса", color="red")
plt.xlabel("Время (с)")
plt.ylabel("Масса (кг)")
plt.title("Масса от времени")
plt.grid()
plt.legend()

plt.tight_layout()
plt.show(block=True)


print("Орбитальная скорость:", round(v_orbit, 2), "м/с")
print("Период одного витка:", round(orbit_period, 2), "с")
print("Время трёх витков:", round(orbit_duration, 2), "с")
print("Максимальная высота:", round(np.max(height_all), 2), "м")
print("Максимальная скорость:", round(np.max(speed_all), 2), "м/с")

if len(solution_descent.t_events[0]) > 0:
    print("Посадка рассчитана.")
    print("Время посадки:", round(time_all[-1], 2), "с")
    print("Скорость при касании:", round(speed_all[-1], 2), "м/с")
else:
    print("За заданное время аппарат не достиг поверхности.")
