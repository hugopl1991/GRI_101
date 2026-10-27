import yaml

from shared.functions import clip_raster, create_dir, get_raster_band
from biotic_value import (
    apply_condition,
    apply_rad_value,
    load_biotic_coefficients,
    map_biotic_value,
    rasterize_rad_shape,
    write_raster,
)


def main() -> None:
    with open("config.yaml", "r", encoding="utf-8") as config_file:
        cfg = yaml.safe_load(config_file)
    paths, data = cfg["Paths"], cfg["Data"]

    area = data["area"]
    year = data["end_year"]
    all_touched = data["all_touched_cond"]
    nodata_cond = data["nodata_cond"]
    id_class_nodata = data["lulc_nodata_classes"]
    condition_scale = data["condition_scale"]
    nodata_bv = data["biotic_value_nodata"]
    vmin = data["axis_min_bv"]
    vmax = data["axis_max_bv"]
    rad_bv_value = data["rad_bv_value"]
    rad_coverage_threshold = data["rad_coverage_threshold"]

    out_path = create_dir(paths["out_dir"])
    tmp_path = create_dir(paths["tmp_dir"])

    fmt = {"AREA": area, "YEAR": year, "END_YEAR": year, "BASE_YEAR": year}

    shp_file = paths["aio_shp_path"].format(**fmt)
    lulc_map = paths["lulc_path"].format(**fmt)
    bv_table = paths["biotic_value_table"].format(**fmt)
    bv_map_name = paths["bv_map_file"].format(**fmt)
    bv_final_name = paths["bv_final_map_file"].format(**fmt)

    if year == data["base_year_compare"]:
        condition_map = f"{out_path}/{paths['milhao_map_file_base'].format(**fmt)}"
    else:
        condition_map = f"{out_path}/{paths['milhao_map_file_end'].format(**fmt)}"

    lulc_map = clip_raster(
        raster_path=lulc_map,
        shp_path=shp_file,
        tmp_path=tmp_path,
        all_touched=all_touched,
    )
    condition_map = clip_raster(
        raster_path=condition_map,
        shp_path=shp_file,
        tmp_path=tmp_path,
        all_touched=all_touched,
    )

    band_lulc, nd_lulc = get_raster_band(lulc_map)
    band_cond, nd_cond = get_raster_band(condition_map)
    nd_cond = nd_cond if nd_cond is not None else nodata_cond

    if band_lulc.shape != band_cond.shape:
        raise ValueError("Condição e MapBiomas recortados têm dimensões diferentes.")

    rad_shape_file = paths.get("rad_shape_file", "")
    rad_mask = (
        rasterize_rad_shape(
            rad_shape_file,
            lulc_map,
            coverage_threshold=rad_coverage_threshold,
        )
        if rad_shape_file
        else None
    )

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

    bv_final = apply_condition(
        bv.copy(),
        band_cond,
        valid=valid,
        condition_nodata=nd_cond,
        condition_scale=condition_scale,
        nodata_bv=nodata_bv,
        min_value=vmin,
        max_value=vmax,
    )
    if rad_mask is not None:
        bv_final = apply_rad_value(
            bv_final,
            rad_mask,
            rad_value=rad_bv_value,
            nodata_bv=nodata_bv,
            min_value=vmin,
            max_value=vmax,
        )

    write_raster(
        f"{out_path}/{bv_map_name}",
        lulc_map,
        bv,
        "Valor biotico por classe MapBiomas (1-100)",
        nodata_bv=nodata_bv,
    )
    write_raster(
        f"{out_path}/{bv_final_name}",
        lulc_map,
        bv_final,
        "Valor biotico final (BV x condicao, 1-100)",
        nodata_bv=nodata_bv,
    )

    print(f"\n[OK] Mapas de valor biotico gerados para {area}/{year}!")


if __name__ == "__main__":
    main()
