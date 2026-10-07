"""Reclassificação de MapBiomas para valor biótico e aplicação da condição."""

from pathlib import Path

import numpy as np
import pandas as pd
import rasterio


def load_biotic_coefficients(path: str) -> dict[int, float]:
    """Carrega os IDs e valores BV definidos explicitamente na tabela."""
    table_path = Path(path)
    if not table_path.is_file():
        raise FileNotFoundError(f"Tabela de BV não encontrada: {table_path}")

    table = pd.read_csv(table_path, sep=None, engine="python")
    table = table.rename(columns={"id_class": "mapbiomas_class"})
    required = {"mapbiomas_class", "bv"}
    missing = required - set(table.columns)
    if missing:
        raise ValueError(
            f"Tabela de BV sem as colunas obrigatórias: {', '.join(sorted(missing))}"
        )

    classes = pd.to_numeric(table["mapbiomas_class"], errors="coerce")
    values = pd.to_numeric(table["bv"], errors="coerce")
    if classes.isna().any() or values.isna().any() or not np.isfinite(values).all():
        raise ValueError("Tabela de BV contém classe ou valor não numérico.")
    if (values < 0).any():
        raise ValueError("Tabela de BV contém valores negativos.")

    clean = pd.DataFrame({"class": classes.astype(int), "bv": values})
    if clean["class"].duplicated().any():
        duplicated = sorted(clean.loc[clean["class"].duplicated(), "class"].unique())
        raise ValueError(f"Tabela de BV contém classes duplicadas: {duplicated}")
    return dict(zip(clean["class"], clean["bv"]))


def map_biotic_value(
    lulc: np.ndarray,
    coefficients: dict[int, float],
    *,
    nodata: int | float | None,
    nodata_classes: set[int] | None = None,
    rad: np.ndarray | None = None,
    rad_nodata: int | float | None = None,
    rad_value: float = 0.2083,
    value_scale: float = 100.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Valoriza classes em uint8 na escala indicada; 255 fica reservado para nodata."""
    if not np.isfinite(value_scale) or value_scale <= 0:
        raise ValueError("value_scale deve ser maior que zero.")

    result = np.zeros(lulc.shape, dtype=np.uint8)
    valid = np.ones(lulc.shape, dtype=bool)
    if nodata is not None:
        valid &= lulc != nodata
    if nodata_classes:
        valid &= ~np.isin(lulc, list(nodata_classes))

    mapped = np.zeros(lulc.shape, dtype=bool)
    for class_id, value in coefficients.items():
        scaled_value = np.rint(value * value_scale)
        if not np.isfinite(scaled_value) or not 0 <= scaled_value < 255:
            raise ValueError(f"Valor BV fora do intervalo uint8 para a classe {class_id}.")
        pixels = lulc == class_id
        result[pixels] = int(scaled_value)
        mapped |= pixels

    if rad is not None:
        if rad.shape != lulc.shape:
            raise ValueError("Raster de RAD não possui a mesma dimensão do MapBiomas.")
        scaled_rad_value = np.rint(rad_value * value_scale)
        if not np.isfinite(scaled_rad_value) or not 0 <= scaled_rad_value < 255:
            raise ValueError("Valor BV de RAD fora do intervalo uint8.")
        rad_pixels = np.ones(rad.shape, dtype=bool)
        if rad_nodata is not None:
            rad_pixels &= rad != rad_nodata
        rad_pixels &= rad != 0
        result[rad_pixels] = int(scaled_rad_value)
        valid = (valid & mapped) | rad_pixels
    else:
        valid &= mapped

    return result, valid


def apply_condition(
    bv: np.ndarray,
    condition: np.ndarray,
    *,
    valid: np.ndarray,
    condition_nodata: int | float | None,
    condition_scale: float = 100.0,
    nodata: int = 255,
) -> np.ndarray:
    """Calcula BVfinal = BV * condição, mantendo BV onde a condição está ausente."""
    if bv.shape != condition.shape or bv.shape != valid.shape:
        raise ValueError("BV, condição e máscara de validade precisam ter a mesma dimensão.")
    if not np.isfinite(condition_scale) or condition_scale <= 0:
        raise ValueError("condition_scale deve ser maior que zero.")

    if nodata != 255:
        raise ValueError("nodata deve ser 255 para rasters uint8.")

    output = np.full(bv.shape, nodata, dtype=np.uint8)
    if condition_nodata is not None:
        condition_valid = condition != condition_nodata
    else:
        condition_valid = np.ones(condition.shape, dtype=bool)
    usable = valid & condition_valid
    without_condition = valid & ~condition_valid
    output[without_condition] = bv[without_condition]
    condition_factor = condition[usable].astype(np.float32) / condition_scale
    output[usable] = np.rint(
        bv[usable] * np.clip(condition_factor, 0.0, 1.0)
    ).astype(np.uint8)
    return output


def preserve_secondary_vegetation_values(
    result: np.ndarray,
    condition: np.ndarray,
    secondary_values: np.ndarray,
    mask: np.ndarray,
    *,
    condition_nodata: int | float | None,
    nodata: int,
) -> np.ndarray:
    """Usa pesos de vegetação secundária onde a condição combinada não tem valor."""
    if (
        result.shape != condition.shape
        or result.shape != secondary_values.shape
        or result.shape != mask.shape
    ):
        raise ValueError(
            "Resultado, condição, valores de vegetação secundária e máscara "
            "precisam ter a mesma dimensão."
        )
    condition_valid = (
        condition != condition_nodata
        if condition_nodata is not None
        else np.ones(condition.shape, dtype=bool)
    )
    copy_pixels = mask & ~condition_valid & (secondary_values != 0)
    result[copy_pixels] = secondary_values[copy_pixels]
    return result


def write_raster(path: str, template: str, data: np.ndarray, nodata: int, description: str) -> None:
    """Escreve um raster uint8 usando o georreferenciamento do template."""
    if nodata != 255:
        raise ValueError("nodata deve ser 255 para rasters uint8.")
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(template) as source:
        profile = source.profile.copy()
        profile.update(dtype="uint8", count=1, nodata=nodata, compress="lzw")
        with rasterio.open(output_path, "w", **profile) as destination:
            destination.set_band_description(1, description)
            destination.write(data.astype(np.uint8, copy=False), 1)
