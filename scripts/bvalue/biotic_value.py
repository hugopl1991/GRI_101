"""Reclassificação de MapBiomas para valor biótico (BV) e aplicação da condição (weights).

Convenção de saída: int8, valores válidos de 1 a 100, nodata = 0.
"""

from pathlib import Path

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from rasterio.features import rasterize
from rasterio.transform import Affine
from rasterio.windows import Window, bounds as window_bounds, transform as window_transform


def load_biotic_coefficients(
    path: str
) -> dict[int, float]:
    """Carrega as classes com BV definido na tabela MapBiomas -> BV."""
    table_path = Path(path)
    if not table_path.is_file():
        raise FileNotFoundError(f"Tabela de BV não encontrada: {table_path}")

    table = pd.read_csv(table_path, sep=";", engine="python")
    table = table.rename(columns={"id_class": "mapbiomas_class"})
    missing = {"mapbiomas_class", "bv"} - set(table.columns)
    if missing:
        raise ValueError(f"Tabela de BV sem as colunas: {', '.join(sorted(missing))}")

    classes = pd.to_numeric(table["mapbiomas_class"], errors="coerce")
    raw_values = table["bv"]
    normalized_values = raw_values.astype("string").str.strip().str.casefold()
    missing_values = raw_values.isna() | normalized_values.isin({"", "none"})
    values = pd.to_numeric(raw_values.mask(missing_values), errors="coerce")
    if classes.isna().any() or not np.equal(classes, np.floor(classes)).all():
        raise ValueError("Tabela de BV contém classe não numérica ou não inteira.")
    if (values.isna() & ~missing_values).any():
        raise ValueError("Tabela de BV contém valor não numérico.")
    present_values = values.dropna()
    if not np.isfinite(present_values).all():
        raise ValueError("Tabela de BV contém valores não finitos.")
    if ((present_values < 0) | (present_values > 1)).any():
        raise ValueError("Valores de BV devem estar no intervalo 0-1.")
    if classes.duplicated().any():
        raise ValueError(
            f"Classes duplicadas na tabela de BV: {sorted(classes[classes.duplicated()].unique())}"
        )

    mapped = values.notna()
    return dict(zip(classes[mapped].astype(int), values[mapped].astype(float)))


def _scale_value(
    value: float,
    min_value: int,
    max_value: int
) -> float:
    """Reescala BV linearmente de 0-1 para a escala metodológica min-max."""
    if not 0 <= value <= 1:
        raise ValueError(f"Valor de BV fora do intervalo 0-1: {value}")
    scaled = min_value + value * (max_value - min_value)
    if not min_value <= scaled <= max_value:
        raise ValueError(f"Valor de BV fora do intervalo {min_value}-{max_value}: {scaled}")
    return scaled


def map_biotic_value(
    lulc: np.ndarray,
    coefficients: dict[int, float],
    *,
    lulc_nodata: int | float | None,
    nodata_classes: set[int] | None = None,
    nodata_bv: int | float,
    max_value: int,
    min_value: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Reclassifica o MapBiomas para BV (1-100).

    Retorna (bv, valid): BV em uint8 (0 onde não há dado) e a máscara de pixels válidos.
    """
    valid = np.ones(lulc.shape, dtype=bool)
    if lulc_nodata is not None:
        valid &= lulc != lulc_nodata
    nodata_classes = set(nodata_classes or ()) | {0}
    valid &= ~np.isin(lulc, list(nodata_classes))

    bv = np.full(lulc.shape, nodata_bv, dtype=np.int8)
    mapped = np.zeros(lulc.shape, dtype=bool)
    for class_id, value in coefficients.items():
        pixels = lulc == class_id
        bv[pixels] = np.floor(_scale_value(value, min_value, max_value) + 0.5)
        mapped |= pixels
    valid &= mapped

    bv[valid] = np.clip(bv[valid], min_value, max_value).astype(np.uint8)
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
    """Multiplica BV pela condição e repõe BV onde a condição é NoData."""
    if bv.shape != condition.shape or bv.shape != valid.shape:
        raise ValueError("BV, condição e máscara de validade precisam ter a mesma dimensão.")
    if not np.isfinite(condition_scale) or condition_scale <= 0:
        raise ValueError("condition_scale deve ser maior que zero.")

    condition_finite = np.isfinite(condition)
    condition_nodata_mask = np.zeros(condition.shape, dtype=bool)
    if condition_nodata is not None:
        condition_nodata_mask = condition_finite & (condition == condition_nodata)

    output = np.full(bv.shape, nodata_bv, dtype=np.int8)

    usable = valid & condition_finite
    product = (
        bv[usable].astype(np.float32)
        * condition[usable].astype(np.float32)
        / condition_scale
    )
    output[usable] = np.clip(np.floor(product + 0.5), min_value, max_value).astype(np.uint8)

    preserve_bv = valid & condition_nodata_mask
    output[preserve_bv] = bv[preserve_bv]
    return output


def apply_rad_value(
    result: np.ndarray,
    rad_mask: np.ndarray,
    *,
    rad_value: float,
    nodata_bv: int | float,
    min_value: int,
    max_value: int,
) -> np.ndarray:
    """Reclassifica todos os pixels da máscara RAD com o valor fixo de RAD."""
    if result.shape != rad_mask.shape:
        raise ValueError("Resultado e máscara de RAD precisam ter a mesma dimensão.")
    if not np.isfinite(rad_value) or not min_value <= rad_value <= max_value:
        raise ValueError(f"BV de RAD deve estar no intervalo {min_value}-{max_value}.")
    valid_rad = rad_mask & (result != nodata_bv)
    result[valid_rad] = int(np.floor(rad_value + 0.5))
    return result


def rasterize_rad_shape(
    shape_path: str,
    reference_path: str,
    coverage_threshold: float,
) -> np.ndarray:
    """
    Estima a cobertura subpixel da RAD por sobre-amostragem 10×10
    e retorna uma máscara booleana contendo apenas os pixels com
    cobertura estimada maior ou igual ao limiar informado.
    Parameters
    ----------
    shape_path : str
        Caminho para o shapefile da RAD.
    reference_path : str
        Caminho para o raster de referência (MapBiomas).
    coverage_threshold : float
        Fração mínima de cobertura RAD necessária para selecionar o pixel.
    Returns
    -------
    np.ndarray
        Máscara booleana com a mesma dimensão do raster de referência.
    """
    if not np.isfinite(coverage_threshold) or not 0 < coverage_threshold <= 1:
        raise ValueError("O limiar de cobertura RAD deve estar no intervalo (0, 1].")

    with rasterio.open(reference_path) as ref:
        ref_crs = ref.crs
        ref_shape = ref.shape
        ref_transform = ref.transform

    shapes = gpd.read_file(shape_path)
    if shapes.empty:
        raise ValueError(f"Shape de RAD vazio: {shape_path}")

    if shapes.crs is None:
        raise ValueError(
            f"Shape de RAD sem CRS definido: {shape_path}"
        )
    if ref_crs is None:
        raise ValueError(
            f"Raster de referência sem CRS definido: {reference_path}"
        )
    shapes = shapes.to_crs(ref_crs)
    valid_geometry = shapes.geometry.notna() & ~shapes.geometry.is_empty
    valid_shapes = shapes.loc[valid_geometry].copy().reset_index(drop=True)
    geometries = [
        geom
        for geom in valid_shapes.geometry
    ]
    if not geometries:
        raise ValueError(
            f"Shape de RAD sem geometrias válidas: {shape_path}"
        )
    height, width = ref_shape
    factor = 10
    tile_size = 256
    mask = np.zeros((height, width), dtype=bool)
    # Índice espacial para seleção eficiente de geometrias por bloco.
    sindex = valid_shapes.sindex
    for row in range(0, height, tile_size):
        tile_height = min(tile_size, height - row)
        for col in range(0, width, tile_size):
            tile_width = min(tile_size, width - col)
            window = Window(
                col_off=col,
                row_off=row,
                width=tile_width,
                height=tile_height,
            )
            left, bottom, right, top = window_bounds(
                window,
                ref_transform,
            )
            # Recupera apenas geometrias cujo envelope intersecta o bloco.
            candidate_idx = list(
                sindex.intersection(
                    (left, bottom, right, top)
                )
            )
            if not candidate_idx:
                continue
            tile_geometries = [
                geometries[i]
                for i in candidate_idx
            ]
            if not tile_geometries:
                continue
            w_transform = window_transform(
                window,
                ref_transform,
            )
            fine_transform = (
                w_transform
                * Affine.scale(
                    1 / factor,
                    1 / factor,
                )
            )
            # Rasterização em resolução 10x maior para estimar
            # cobertura fracionária dos pixels.
            fine = rasterize(
                ((geom, 1) for geom in tile_geometries),
                out_shape=(
                    tile_height * factor,
                    tile_width * factor,
                ),
                transform=fine_transform,
                fill=0,
                dtype=np.uint8,
            )
            coverage = (
                fine.astype(np.float32)
                .reshape(
                    tile_height,
                    factor,
                    tile_width,
                    factor,
                )
                .mean(axis=(1, 3))
            )
            mask[
                row : row + tile_height,
                col : col + tile_width,
            ] = coverage >= coverage_threshold
    return mask


def write_raster(
    path: str,
    template: str,
    data: np.ndarray,
    description: str,
    nodata_bv: int | float,
) -> str:
    """Escreve um raster int8 (nodata = 0) usando o georreferenciamento do template."""
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(template) as source:
        profile = source.profile.copy()
    profile.update(dtype="int8", count=1, nodata=nodata_bv, compress="lzw")
    with rasterio.open(output_path, "w", **profile) as dest:
        dest.set_band_description(1, description)
        dest.write(data.astype(np.int8, copy=False), 1)
    return str(output_path)
