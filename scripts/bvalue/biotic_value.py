"""Reclassificação de MapBiomas para valor biótico (BV) e aplicação da condição (weights).

Convenção de saída (igual ao map_weights_100): uint8, valores válidos de 1 a 100,
nodata = 0.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import rasterio


def load_biotic_coefficients(path: str) -> dict[int, float]:
    """Carrega a tabela MapBiomas -> BV (colunas id_class,bv ou mapbiomas_class,bv)."""
    table_path = Path(path)
    if not table_path.is_file():
        raise FileNotFoundError(f"Tabela de BV não encontrada: {table_path}")

    table = pd.read_csv(table_path, sep=None, engine="python")
    table = table.rename(columns={"id_class": "mapbiomas_class"})
    missing = {"mapbiomas_class", "bv"} - set(table.columns)
    if missing:
        raise ValueError(f"Tabela de BV sem as colunas: {', '.join(sorted(missing))}")

    classes = pd.to_numeric(table["mapbiomas_class"], errors="coerce")
    values = pd.to_numeric(table["bv"], errors="coerce")
    if classes.isna().any() or values.isna().any() or not np.isfinite(values).all():
        raise ValueError("Tabela de BV contém classe ou valor não numérico.")
    if (values < 0).any():
        raise ValueError("Tabela de BV contém valores negativos.")
    if classes.duplicated().any():
        raise ValueError(
            f"Classes duplicadas na tabela de BV: {sorted(classes[classes.duplicated()].unique())}"
        )

    return dict(zip(classes.astype(int), values.astype(float)))


def _scale_value(value: float, scale: float, max_value: int) -> int:
    """Converte BV (0-1) para a escala 0-100 em inteiro."""
    scaled = int(np.rint(value * scale))
    if not 0 <= scaled <= max_value:
        raise ValueError(f"Valor de BV fora do intervalo 0-{max_value}: {value} x {scale} = {scaled}")
    return scaled


def map_biotic_value(
    lulc: np.ndarray,
    coefficients: dict[int, float],
    *,
    lulc_nodata: int | float | None,
    nodata_classes: set[int] | None = None,
    rad_mask: np.ndarray | None = None,
    rad_value: float,
    scale: float,
    nodata_bv: int | float,
    max_value: int,
    min_value: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Reclassifica o MapBiomas para BV (1-100).

    Retorna (bv, valid): bv em uint8 (0 onde não há dado) e a máscara de pixels válidos.
    """
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("scale deve ser maior que zero.")

    valid = np.ones(lulc.shape, dtype=bool)
    if lulc_nodata is not None:
        valid &= lulc != lulc_nodata
    if nodata_classes:
        valid &= ~np.isin(lulc, list(nodata_classes))

    bv = np.zeros(lulc.shape, dtype=np.uint8)
    mapped = np.zeros(lulc.shape, dtype=bool)
    for class_id, value in coefficients.items():
        pixels = lulc == class_id
        bv[pixels] = _scale_value(value, scale, max_value)
        mapped |= pixels
    valid &= mapped

    # RAD sobrescreve o BV por classe e é sempre válido
    if rad_mask is not None:
        if rad_mask.shape != lulc.shape:
            raise ValueError("Máscara de RAD não possui a mesma dimensão do MapBiomas.")
        bv[rad_mask] = _scale_value(rad_value, scale, max_value)
        valid |= rad_mask

    bv[valid] = np.clip(bv[valid], min_value, max_value)
    bv[~valid] = nodata_bv
    return bv, valid


def apply_condition(
    bv: np.ndarray,
    condition: np.ndarray,
    *,
    valid: np.ndarray,
    condition_nodata: int | float | None,
    condition_scale: float,
    nodata_bv: int | float,
    min_value: int,
    max_value: int,
) -> np.ndarray:
    """BVfinal = BV x condição/100 (1-100), mantendo o BV onde a condição está ausente."""
    if bv.shape != condition.shape or bv.shape != valid.shape:
        raise ValueError("BV, condição e máscara de validade precisam ter a mesma dimensão.")
    if not np.isfinite(condition_scale) or condition_scale <= 0:
        raise ValueError("condition_scale deve ser maior que zero.")

    if condition_nodata is not None:
        condition_valid = condition != condition_nodata
    else:
        condition_valid = np.ones(condition.shape, dtype=bool)

    output = np.full(bv.shape, nodata_bv, dtype=np.uint8)

    usable = valid & condition_valid
    without_condition = valid & ~condition_valid
    output[without_condition] = bv[without_condition]

    factor = np.clip(condition[usable].astype(np.float32) / condition_scale, 0.0, 1.0)
    output[usable] = np.clip(np.rint(bv[usable] * factor), min_value, max_value).astype(np.uint8)
    return output


def preserve_secondary_vegetation_values(
    result: np.ndarray,
    condition: np.ndarray,
    secondary_values: np.ndarray,
    mask: np.ndarray,
    *,
    condition_nodata: int | float | None,
    min_value: int,
    max_value: int,
) -> np.ndarray:
    """Usa os pesos de vegetação secundária (1-100) onde a condição não tem valor."""
    if (
        result.shape != condition.shape
        or result.shape != secondary_values.shape
        or result.shape != mask.shape
    ):
        raise ValueError(
            "Resultado, condição, valores de vegetação secundária e máscara "
            "precisam ter a mesma dimensão."
        )
    if condition_nodata is not None:
        condition_valid = condition != condition_nodata
    else:
        condition_valid = np.ones(condition.shape, dtype=bool)

    copy_pixels = mask & ~condition_valid
    result[copy_pixels] = np.clip(secondary_values[copy_pixels], min_value, max_value).astype(np.uint8)
    return result


def write_raster(path: str, template: str, data: np.ndarray, description: str, nodata_bv: int | float,) -> str:
    """Escreve um raster uint8 (nodata = 0) usando o georreferenciamento do template."""
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(template) as source:
        profile = source.profile.copy()
    profile.update(dtype="uint8", count=1, nodata=nodata_bv, compress="lzw")
    with rasterio.open(output_path, "w", **profile) as dest:
        dest.set_band_description(1, description)
        dest.write(data.astype(np.uint8, copy=False), 1)
    return str(output_path)
