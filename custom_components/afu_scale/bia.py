"""AFU 体脂秤 BIA 身体成分计算。"""

from __future__ import annotations

import struct


def f32(x: float) -> float:
    """把 double round 到最近的 float32 再回 double（模拟 Kotlin .toFloat()）。"""
    return struct.unpack("f", struct.pack("f", x))[0]


def body_fat_percent(
    weight_kg: float, height_cm: float, age: int, sex: int, impedance_ohm: float
) -> float | None:
    """体脂率（%）。sex: 1=男 0=女；阻抗为 0 返回 None。结果钳制 [5,80]，保留 1 位。"""
    if impedance_ohm == 0:
        return None
    h = f32(height_cm / 100.0)
    hd = h
    h2 = hd * hd
    if sex == 1:
        h2f = f32(h * f32(h * -486583.0))
        r = 1625303.0 / impedance_ohm / impedance_ohm
        r += 9.146 * weight_kg / h2 / impedance_ohm
        r += h2f / weight_kg / impedance_ohm + 61.8
        r += -251.193 * h2 / weight_kg / age
        r += impedance_ohm * -0.0139
        r += age * 0.05975
    else:
        h2f = f32(h * f32(h * -382280.0))
        r = -186.422 * h2 / weight_kg + 58.82
        r += h2f / weight_kg / impedance_ohm
        r += 128.005 * weight_kg / hd / impedance_ohm
        r += -0.0728 * weight_kg / hd
        r += 7816.359 / hd / impedance_ohm
        r += -3.333 * weight_kg / h2 / age
    clamped = f32(r)
    clamped = max(5.0, min(80.0, clamped))
    return f32(round(clamped * 10.0) / 10.0)


def body_composition(
    sex: int, age: int, height_cm: float, weight_kg: float, body_fat_pct: float
) -> dict | None:
    """由体重+体脂率推导水分/骨骼肌/骨量/内脏脂肪/蛋白质/去脂体重。

    返回 dict（water/skeletal_muscle_pct/bone/protein 为 %，bone/fat_free_mass 为 kg，
    visceral_fat 为指数）；超出验证输入范围返回 None。
    """
    if sex > 1 or not (10 <= age <= 99):
        return None
    if not (90 <= height_cm <= 240) or not (10 <= weight_kg <= 200):
        return None
    height_cm = f32(height_cm)
    weight_kg = f32(weight_kg)
    bf = float(body_fat_pct)
    w = float(weight_kg)
    h = float(height_cm)
    band_low = 4.0
    band_high = 75.0
    if (bf <= band_low and bf <= 3.999) or (
        bf >= band_high and (bf <= 74.999 or bf > 75.001)
    ):
        return None
    band_low_b = bf <= band_low
    band_high_b = bf >= band_high

    hc2 = f32(height_cm * height_cm)
    bmi = f32(w * 10000.0 / hc2)

    # _recompute_bf：由 BMI + 实测体脂反推内部脂肪率
    if sex == 0:
        if age <= 15:
            num = f32(f32(-556421.0 / bmi) + 17387.0)
            denom = bf - 44.19
        else:
            num = f32(f32(-518695.0 / bmi) + 15802.0)
            denom = bf - 42.86 + age * -0.057
    else:
        if age <= 15:
            num = f32(f32(-506791.0 / bmi) + 12009.0)
            denom = bf - 63.25 + age * 1.121
        else:
            num = f32(f32(-460857.0 / bmi) + 10645.0)
            denom = bf - 37.74 + age * -0.0511
    recomputed_bf = f32(num / denom)

    # _body_rate (c0)
    if band_low_b:
        c0 = f32(66.5 if sex == 0 else 66.0)
    elif band_high_b:
        c0 = f32(18.0 if sex == 0 else 15.0)
    elif sex == 0:
        s2 = f32(3752.4 * height_cm)
        s2 = f32(s2 * height_cm)
        s3 = f32(444.93 + f32(556707.0 / recomputed_bf))
        s2 = f32(s2 / recomputed_bf)
        s3 = f32(s3 / weight_kg)
        s2 = f32(s2 / 10000.0)
        sa = f32(10276.0 / recomputed_bf)
        s2 = f32(s3 + s2)
        c0 = f32(24.305 + (s2 - sa))
    else:
        s2 = f32(3705.3 * height_cm)
        s2 = f32(s2 * height_cm)
        s3 = f32(299.43 + f32(696819.0 / recomputed_bf))
        s2 = f32(s2 / recomputed_bf)
        s3 = f32(s3 / weight_kg)
        s2 = f32(s2 / 10000.0)
        sa = f32(10770.0 / recomputed_bf)
        s2 = f32(s3 + s2)
        c0 = f32(29.61 + (s2 - sa))

    c4 = f32(c0 * w / 100.0)

    # 骨量
    if band_low_b or band_high_b:
        if band_low_b:
            fac = 5.8 if sex == 0 else 5.0
        else:
            fac = 1.6 if sex == 0 else 1.3
        bone_mass_kg = f32(f32(w * fac) / 100.0)
    else:
        fac = 0.061 if sex == 0 else 0.052
        p1 = f32(w * fac)
        p2 = f32(100.0 - bf)
        bone_mass_kg = f32(p1 * p2 / 100.0)

    # 骨骼肌率 s1 / 总肌肉率 s4
    if band_low_b:
        s1 = f32(56.6 if sex == 0 else 59.0)
        s4 = f32(90.2 if sex == 0 else 91.0)
    elif band_high_b:
        s1 = f32(15.1 if sex == 0 else 17.9)
        s4 = f32(23.4 if sex == 0 else 23.7)
    else:
        if sex == 0:
            s1 = f32(f32(c0 * 0.857) - 0.36)
        else:
            s1 = f32(c0 * 0.895)
        mf = 0.939 if sex == 0 else 0.948
        s4 = f32(mf * f32(100.0 - f32(bf)))

    skeletal_muscle_pct = f32(f32(s1 * w) / 100.0) * 100.0 / w
    muscle_kg = f32(f32(s4 * w) / 100.0)
    protein_rate = f32(f32(muscle_kg - c4) * 100.0 / w)

    # 内脏脂肪指数 VFAL
    if band_low_b:
        vfal = 1
    elif band_high_b:
        vfal = 30
    elif sex == 1:
        bf64 = float(recomputed_bf)
        acc = 77.216 / bf64 + 0.068
        acc *= w
        d17 = acc + 0.5
        d5 = f32(-5489.0 / recomputed_bf) + 2.8
        d5 *= h
        d5 *= h
        d6 = d17 + d5 / 10000.0
        d6 += 6096.3 / bf64
        raw = int(-1.22 + (d6 + 0.1668 * age))
        vfal = 1 if raw <= 0 else (30 if raw > 30 else raw)
    else:
        bf64 = float(recomputed_bf)
        acc = 71.92 / bf64 + 0.0876
        acc *= w
        d17 = acc + 0.5
        d5 = f32(-1261.7 / bf64) - 2.88
        d5 *= h
        d5 *= h
        d6 = d17 + d5 / 10000.0
        d6 += -1545.6 / bf64
        raw = int(5.9 + (d6 + 0.068 * age))
        vfal = 1 if raw <= 0 else (30 if raw > 30 else raw)

    bone_pct = bone_mass_kg * 100.0 / w
    fat_mass_kg = f32(w * bf)
    fat_free_mass_kg = f32(w + f32(fat_mass_kg / -100.0))

    return {
        "water": 100.0 - bf - bone_pct - protein_rate,
        "skeletal_muscle_pct": skeletal_muscle_pct,
        "bone": bone_mass_kg,
        "visceral_fat": vfal,
        "protein": protein_rate,
        "fat_free_mass": fat_free_mass_kg,
    }
