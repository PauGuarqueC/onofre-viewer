"""
ONOFRE — Rothermel amb pyretechnics (ROS/FLI)
==============================================
Les mateixes funcions que la cel·la "Utilitats pyretechnics" de
~/projectes/ros/Simu_ROS_pyretechnics.ipynb.

Unitats de pyretechnics:
  - humitats      → fracció (0.06 = 6 %)
  - vent          → km/h a 10 m
  - pendent       → rise/run (0.10 = 10 %), NO graus
  - upwind_dir    → graus des del N, d'on VE el vent
  - ROS de sortida → m/min  (aquí el passem a m/s)
"""
import numpy as np
from pyretechnics.space_time_cube import SpaceTimeCube
import pyretechnics.burn_cells as bc
import pyretechnics.fuel_models as fm

LB_FT2_TO_KG_M2 = 4.88243
NB_CODE  = 91          # NB1 (no cremable) — pyretechnics no té el codi 0
H_MARC   = 14700.0     # kJ/kg — heat content (Finney et al. 2021)


# ── Models de combustible ────────────────────────────────────────────────────
def _get_fm_field(code, field):
    """Compilat (Cython) → get_fuel_model retorna dict; Python pur → objecte."""
    f = fm.get_fuel_model(int(code))
    return f[field] if isinstance(f, dict) else getattr(f, field)

def _fuel_exists(code):
    """Existeix a la taula de pyretechnics i és cremable (91–99 = NB)."""
    code = int(code)
    if not fm.fuel_model_exists(code):
        return False
    try:
        return bool(_get_fm_field(code, "burnable"))
    except (KeyError, AttributeError):
        return not (91 <= code <= 99)

def fuel_loads_kgm2(code):
    """
    Càrregues del model en kg/m², ordre de pyretechnics:
    [mort 1h, mort 10h, mort 100h, mort herbaci, viu herbaci, viu llenyós]
    (abans de la càrrega dinàmica: 'mort herbaci' = 0)
    """
    return np.asarray(_get_fm_field(code, "w_o"), dtype=float) * LB_FT2_TO_KG_M2

def fuel_total_load_kgm2(code):
    """Càrrega total (morta + viva), kg/m²."""
    return float(fuel_loads_kgm2(code).sum())

def fuel_dead_load_kgm2(code):
    """Només 1h + 10h + 100h, kg/m²."""
    return float(fuel_loads_kgm2(code)[:3].sum())

def to_pyr_fuel_codes(fuel_map):
    """Codis S&B → codis per a pyretechnics (tot el no cremable/desconegut → NB1)."""
    codes_ok = [int(c) for c in np.unique(fuel_map) if _fuel_exists(c)]
    burnable = np.isin(fuel_map, codes_ok)
    return np.where(burnable, fuel_map, NB_CODE).astype(np.float32), burnable, codes_ok


# ── Vent ─────────────────────────────────────────────────────────────────────
def upwind_from_uv(u, v):
    """Direcció D'ON VE el vent (graus des del N, sentit horari)."""
    return (np.degrees(np.arctan2(-u, -v)) + 360.0) % 360.0


# ── Rothermel sobre graella ──────────────────────────────────────────────────
def rothermel_grid(shape, fuel_pyr, wind10_kmh, mc1, mc10, mc100, mc_herb, mc_woody,
                   slope_ratio=0.0, aspect=0.0, upwind_dir=None):
    """
    Rothermel (pyretechnics) de front de cap per a totes les cel·les i timesteps.

    shape        : (nt, ny, nx)
    Cada input pot ser escalar, 2D (ny, nx) o 3D (nt, ny, nx).
    upwind_dir=None → vent alineat amb el pendent (= màxima propagació,
                      com run_surface_fire_in_direction_of_max_spread)

    Retorna (ros_ms, fli_byram_kWm, fire_type), tots (nt, ny, nx).
    """
    nt, ny, nx = shape

    def cube(a):
        a = np.asarray(a, dtype=np.float32)
        if a.ndim == 0:
            a = np.full((ny, nx), a, dtype=np.float32)
        return SpaceTimeCube(shape, np.ascontiguousarray(a))

    if upwind_dir is None:
        upwind_dir = aspect                      # el vent ve de baix → bufa pendent amunt

    zeros = np.zeros((ny, nx), dtype=np.float32)
    cubes = {
        "slope":                         cube(slope_ratio),
        "aspect":                        cube(aspect),
        "fuel_model":                    cube(fuel_pyr),
        "canopy_cover":                  cube(zeros),   # sense coberta (com amb pyrothermel)
        "canopy_height":                 cube(zeros),
        "canopy_base_height":            cube(zeros),
        "canopy_bulk_density":           cube(zeros),
        "wind_speed_10m":                cube(np.nan_to_num(wind10_kmh, nan=0.0)),
        "upwind_direction":              cube(upwind_dir),
        "fuel_moisture_dead_1hr":        cube(mc1),
        "fuel_moisture_dead_10hr":       cube(mc10),
        "fuel_moisture_dead_100hr":      cube(mc100),
        "fuel_moisture_live_herbaceous": cube(mc_herb),
        "fuel_moisture_live_woody":      cube(mc_woody),
        "foliar_moisture":               cube(1.0),     # només s'usa amb copes
    }
    ros  = np.zeros(shape, dtype=np.float32)
    fli  = np.zeros(shape, dtype=np.float32)
    ftyp = np.zeros(shape, dtype=np.uint8)
    for t in range(nt):
        out = bc.burn_all_cells_as_head_fire(cubes, t)
        ros[t]  = out["spread_rate"] / 60.0             # m/min → m/s
        fli[t]  = out["fireline_intensity"]             # kW/m (Byram)
        ftyp[t] = out["fire_type"]
    return ros, fli, ftyp

def rothermel_with_nan_moisture(shape, fuel_pyr, burnable, mc1_pct, mc10_pct, **kw):
    """
    Igual que rothermel_grid però amb mc1/mc10 en % que poden tenir NaN
    (cel·les sense humitat Nelson). Aquestes cel·les queden amb ROS = NaN
    en lloc d'inventar-se una humitat. Les no cremables → 0.
    """
    no_fm = np.isnan(mc1_pct) | np.isnan(mc10_pct)
    ros, fli, ftyp = rothermel_grid(
        shape, fuel_pyr,
        mc1=np.nan_to_num(mc1_pct / 100.0, nan=0.30),     # valor qualsevol, es descarta
        mc10=np.nan_to_num(mc10_pct / 100.0, nan=0.30),
        **kw,
    )
    bad = no_fm & burnable[None]
    if bad.any():
        n = int(bad.any(axis=0).sum())
        print(f"⚠ {n} cel·les cremables sense humitat Nelson en algun moment → ROS = NaN")
    burn3 = np.broadcast_to(burnable[None], shape)
    ros = np.where(bad, np.nan, np.where(burn3, ros, 0.0)).astype(np.float32)
    fli = np.where(bad, np.nan, np.where(burn3, fli, 0.0)).astype(np.float32)
    return ros, fli, ftyp


# ── FLI Marc Castellnou (vectoritzada) ───────────────────────────────────────
def fli_marc(ros_ms, w_total_kgm2, ffmc_pct):
    """Mateixa fórmula que abans; accepta escalars o arrays. NaN → NaN."""
    ros_ms = np.asarray(ros_ms, dtype=np.float64)
    ffmc   = np.asarray(ffmc_pct, dtype=np.float64)
    frac_consumed = np.clip((21.0 - ffmc) / (21.0 - 3.0), 0.0, 1.0)
    heat_factor   = 1.0308 - 0.048 * ffmc
    fli = H_MARC * w_total_kgm2 * frac_consumed * heat_factor * ros_ms
    fli = np.where(ffmc >= 21.0, 0.0, np.maximum(fli, 0.0))
    return fli if fli.ndim else float(fli)

def load_map(fuel_map, loads_by_code):
    """Mapa 2D de càrrega (kg/m²) a partir d'un dict {codi: càrrega}."""
    out = np.zeros(fuel_map.shape, dtype=np.float64)
    for c, w in loads_by_code.items():
        out[fuel_map == c] = w
    return out
