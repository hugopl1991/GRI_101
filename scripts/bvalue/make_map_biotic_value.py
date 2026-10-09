import warnings

import yaml
import numpy as np
import geopandas as gpd
import rasterio
from rasterio.features import rasterize

warnings.filterwarnings("ignore")

from shared.functions import *
from biotic_value import *

def rasterize_rad_shape(shape_path: str, reference_path: str) -> np.ndarray:
    """Rasteriza o shape RAD no grid do MapBiomas recortado. Retorna máscara booleana."""
    with rasterio.open(reference_path) as ref:
        ref_crs, ref_shape, ref_transform = ref.crs, ref.shape, ref.transform

    shapes = gpd.read_file(shape_path)
    if shapes.empty:
        raise ValueError(f"Shape de RAD vazio: {shape_path}")
    if shapes.crs is None or ref_crs is None:
        raise ValueError("Shape de RAD ou MapBiomas sem CRS definido.")

    shapes = shapes.to_crs(ref_crs)
    burned = rasterize(
        ((geom, 1) for geom in shapes.geometry if geom is not None),
        out_shape=ref_shape,
        transform=ref_transform,
        fill=0,
        dtype="uint8",
        all_touched=True,
    )
    return burned > 0


# =============================================================================
# CONFIGURAÇÃO
# =============================================================================
with open('config.yaml', 'r', encoding='utf-8') as f:
    cfg = yaml.safe_load(f)
PATHS, DATA = cfg['Paths'], cfg['Data']

area = DATA['area']
year = DATA['end_year']
all_touched = DATA['all_touched_cond']
nodata_cond = DATA['nodata_cond']   # nodata do raster de condição (weights) = 0
id_class_nodata = DATA['lulc_nodata_classes']
bv_scale = DATA['biotic_value_scale']
condition_scale = DATA['condition_scale']
nodata_bv = DATA['biotic_value_nodata']
vmin = DATA['axis_min_bv']     
vmax = DATA['axis_max_bv']
rad_bv_value = DATA['rad_bv_value']

out_path = create_dir(PATHS['out_dir'])
tmp_path = create_dir(PATHS['tmp_path'])

fmt = dict(AREA=area, YEAR=year, END_YEAR=year, BASE_YEAR=year)

shp_file = PATHS['shp_file'].format(**fmt)
lulc_map = PATHS['lulc_path'].format(**fmt)
bv_table = PATHS['biotic_value_table'].format(**fmt)
bv_map_name = PATHS.get('bv_map_file', 'map_biotic_value_{AREA}_{YEAR}.tif').format(**fmt)
bv_final_name = PATHS.get('bv_final_map_file', 'map_biotic_value_final_{AREA}_{YEAR}.tif').format(**fmt)

# Condição (weights): ano base usa o mapa do ano base, senão o do ano final
if year == DATA['base_year_compare']:
    condition_map = PATHS['condition_map_file_base'].format(**fmt)
else:
    condition_map = PATHS['condition_map_file_end'].format(**fmt)

# =============================================================================
# RECORTE
# =============================================================================
lulc_map = clip_raster(raster_path=lulc_map, shp_path=shp_file,
                       tmp_path=tmp_path, all_touched=all_touched)
condition_map = clip_raster(raster_path=condition_map, shp_path=shp_file,
                            tmp_path=tmp_path, all_touched=all_touched)

band_lulc, nd_lulc = get_raster_band(lulc_map)
band_cond, nd_cond = get_raster_band(condition_map)
nd_cond = nd_cond if nd_cond is not None else nodata_cond

if band_lulc.shape != band_cond.shape:
    raise ValueError("Condição e MapBiomas recortados têm dimensões diferentes.")

# =============================================================================
# VEGETAÇÃO SECUNDÁRIA (opcional)
# =============================================================================
sec_veg_mask = None
sec_veg_values = None
if DATA.get('secondary_vegetation_mask', True):
    sec_veg_weight = PATHS['sec_veg_weight_map_file'].format(**fmt)
    sec_veg_weight = clip_raster(raster_path=sec_veg_weight, shp_path=shp_file,
                                 tmp_path=tmp_path, all_touched=all_touched)
    band_sec, nd_sec = get_raster_band(sec_veg_weight)
    if band_sec.shape != band_lulc.shape:
        raise ValueError("Vegetação secundária e MapBiomas recortados têm dimensões diferentes.")

    band_sec = band_sec.astype('int32')
    sec_veg_mask = band_sec > 0
    if nd_sec is not None:
        sec_veg_mask &= band_sec != nd_sec
    sec_veg_values = np.where(sec_veg_mask, np.clip(band_sec, 1, 100), 0).astype(np.uint8)

# =============================================================================
# RAD (opcional)
# =============================================================================
rad_mask = None
rad_shape_file = PATHS.get('rad_shape_file', '')
if rad_shape_file:
    rad_mask = rasterize_rad_shape(rad_shape_file, lulc_map)

# =============================================================================
# BV POR CLASSE E BV FINAL
# =============================================================================
coefficients = load_biotic_coefficients(bv_table)

bv, valid = map_biotic_value(
    band_lulc,
    coefficients,
    lulc_nodata=nd_lulc,
    nodata_classes=id_class_nodata,
    rad_mask=rad_mask,
    rad_value=rad_bv_value,
    scale=bv_scale,
    nodata_bv=nodata_bv,
    max_value=vmax,
    min_value=vmin,
)

# Mapa de BV por classe: vegetação secundária fica sem BV de classe
bv_map = bv.copy()
if sec_veg_mask is not None:
    bv_map[sec_veg_mask] = nodata_bv

# BVfinal = BV x condição (BV mantido onde não há condição)
bv_final = apply_condition(bv, band_cond, valid=valid,
                           condition_nodata=nd_cond, condition_scale=condition_scale, 
                           nodata_bv=nodata_bv, max_value=vmax, min_value=vmin
)

# Vegetação secundária: usa o peso da vegetação secundária onde a condição não tem valor
if sec_veg_mask is not None:
    bv_final = preserve_secondary_vegetation_values(
        bv_final, band_cond, sec_veg_values, sec_veg_mask,
        condition_nodata=nd_cond, max_value=vmax, min_value=vmin
    )

# =============================================================================
# SAÍDAS (uint8, 1-100, nodata = 0)
# =============================================================================
write_raster(f"{out_path}/{bv_map_name}", lulc_map, bv_map,
             'Valor biotico por classe MapBiomas (1-100)', nodata_bv=nodata_bv
)


write_raster(f"{out_path}/{bv_final_name}", lulc_map, bv_final,
             'Valor biotico final (BV x condicao, 1-100)', nodata_bv=nodata_bv
)

print(f"\n[OK] Mapas de valor biotico gerados para {area}/{year}!")
