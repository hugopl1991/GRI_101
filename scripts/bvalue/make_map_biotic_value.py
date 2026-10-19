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
condition_scale = DATA['condition_scale']
nodata_bv = DATA['biotic_value_nodata']
vmin = DATA['axis_min_bv']     
vmax = DATA['axis_max_bv']
rad_bv_value = DATA['rad_bv_value']

out_path = create_dir(PATHS['out_dir'])
tmp_path = create_dir(PATHS['tmp_dir'])

fmt = dict(AREA=area, YEAR=year, END_YEAR=year, BASE_YEAR=year)

shp_file = PATHS['aio_shp_path'].format(**fmt)
lulc_map = PATHS['lulc_path'].format(**fmt)
bv_table = PATHS['biotic_value_table'].format(**fmt)
bv_map_name = PATHS['bv_map_file'].format(**fmt)
bv_final_name = PATHS['bv_final_map_file'].format(**fmt)

# Condição (weights 1-100): seleciona o mapa do ano solicitado
if year == DATA['base_year_compare']:
    condition_map = (f"{out_path}/{PATHS['milhao_map_file_base'].format(**fmt)}")
else:
    condition_map = (f"{out_path}/{PATHS['milhao_map_file_end'].format(**fmt)}") 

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
    nodata_classes=set(id_class_nodata),
    nodata_bv=nodata_bv,
    max_value=vmax,
    min_value=vmin,
)

# 1. Multiplica BV por condição; 2. repõe BV onde condição é NoData (0).
bv_map = bv.copy()
bv_final = apply_condition(bv_map, band_cond, valid=valid,
                           condition_nodata=nd_cond, condition_scale=condition_scale, 
                           nodata_bv=nodata_bv, min_value=vmin, max_value=vmax
)

# Após multiplicação e reposição dos pixels com condição NoData, reclassifica RAD
if rad_mask is not None:
    bv_final = apply_rad_value(
        bv_final, rad_mask, rad_value=rad_bv_value, min_value=vmin, max_value=vmax
    )

# =============================================================================
# SAÍDAS int8; valores válidos 1-100, NoData = 0
# =============================================================================
write_raster(f"{out_path}/{bv_map_name}", lulc_map, bv_map,
             'Valor biotico por classe MapBiomas (1-100)', nodata_bv=nodata_bv
)


write_raster(f"{out_path}/{bv_final_name}", lulc_map, bv_final,
             'Valor biotico final (BV x condicao, 1-100)', nodata_bv=nodata_bv
)

print(f"\n[OK] Mapas de valor biotico gerados para {area}/{year}!")
