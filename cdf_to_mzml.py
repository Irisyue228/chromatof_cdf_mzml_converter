#!/usr/bin/env python3
"""Convert flat ANDI-MS NetCDF exports to indexed MS1 EI mzML."""
import argparse
import base64
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import zlib

VERSION = "1.0.0"
TIME_FACTORS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "ms": .001, "msec": .001, "millisecond": .001, "milliseconds": .001,
    "min": 60, "mins": 60, "minute": 60, "minutes": 60,
}
MS = "{http://psi.hupo.org/ms/mzml}"
FIELDS = ("mass_values", "intensity_values", "scan_acquisition_time")


def attribute(obj, name):
    value = obj.getncattr(name) if name in obj.ncattrs() else ""
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    return str(value).strip(" \t\r\n\x00")


def numeric(variable, selection=slice(None), integer=False):
    values = variable[selection]
    if np.ma.getmaskarray(values).any():
        raise ValueError(f"{variable.name}: contains missing or masked values")
    values = np.asarray(values)
    if values.dtype.kind not in ("iu" if integer else "iuf"):
        raise ValueError(f"{variable.name}: unexpected numeric type {values.dtype}")
    if not np.isfinite(values).all():
        raise ValueError(f"{variable.name}: contains NaN or infinity")
    return values


def layout(dataset, index_base):
    variables = dataset.variables
    missing = [name for name in FIELDS if name not in variables]
    if missing:
        raise ValueError(f"missing variables: {', '.join(missing)}; use --inspect")
    mass, intensity, time = (variables[name] for name in FIELDS)
    index, count = variables.get("scan_index"), variables.get("point_count")
    if index is None and count is None:
        raise ValueError("need scan_index or point_count")
    if mass.ndim != 1 or intensity.dimensions != mass.dimensions or time.ndim != 1:
        raise ValueError("expected aligned 1-D mass/intensity arrays and 1-D scan times")
    total, scans = len(mass), len(time)
    if not total or not scans:
        raise ValueError("empty point or scan dimension")
    for var in (index, count, variables.get("flag_count")):
        if var is not None and var.dimensions != time.dimensions:
            raise ValueError(f"{var.name}: must share the scan-time dimension")
    flags = variables.get("flag_count")
    if flags is not None and np.any(numeric(flags, integer=True) != 0):
        raise ValueError("nonzero flag_count; embedded ANDI flag layouts are unsupported")

    starts = None
    if index is not None:
        starts = [int(value) - index_base for value in numeric(index, integer=True)]
        if starts[0] != 0 or any(start < 0 or start > total for start in starts):
            raise ValueError("scan_index has an unexpected origin or is out of bounds")
    if count is None:
        counts = [end - start for start, end in zip(starts, starts[1:] + [total])]
    else:
        counts = [int(value) for value in numeric(count, integer=True)]

    slices = []
    end = 0
    for i, size in enumerate(counts):
        start = end if starts is None else starts[i]
        if start != end or size < 0 or size > total - start:
            raise ValueError(f"scan {i + 1}: inconsistent scan_index/point_count or point bounds")
        end = start + size
        slices.append(slice(start, end))
    if end != total:
        raise ValueError(f"scan layout accounts for {end} of {total} points")
    return mass, intensity, time, slices


def retention_times(dataset, variable, override):
    declared = attribute(variable, "units") or attribute(dataset, "units")
    unit = override or declared.lower()
    if unit not in TIME_FACTORS:
        raise ValueError(f"unknown/missing scan time units {declared!r}; confirm and set --time-unit")
    if override:
        print(f"  time override: {override} (CDF: {declared or 'missing'})", file=sys.stderr)
    times = numeric(variable).astype(np.float64) * TIME_FACTORS[unit]
    if not np.isfinite(times).all() or times[0] < 0 or np.any(times[1:] < times[:-1]):
        raise ValueError("scan times must be finite, nonnegative and nondecreasing")
    return times


def spectrum_mode(dataset, requested):
    declared = attribute(dataset, "experiment_type").lower()
    if requested != "auto":
        return requested == "centroid"
    if "centroid" in declared:
        return True
    if "profile" in declared or declared == "continuum mass spectrum":
        return False
    raise ValueError("unknown spectrum mode; confirm and set --spectrum-mode centroid or profile")


def polarity(dataset, requested):
    if requested != "auto":
        return None if requested == "unknown" else f"{requested} scan"
    value = attribute(dataset, "test_ionization_polarity").lower()
    for name in ("positive", "negative"):
        if value in (name, f"{name} polarity", f"{name} scan"):
            return f"{name} scan"
    return None


def points(mass, intensity, region):
    mz = numeric(mass, region).astype(np.float64)
    abundance = numeric(intensity, region).astype(np.float64)
    if np.any(mz <= 0):
        raise ValueError("m/z must be positive")
    return mz, abundance


def source_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha1").hexdigest()


def metadata(dataset, keys):
    params = []
    for key in keys:
        value = attribute(dataset, key)
        variable = dataset.variables.get(key)
        if not value and variable is not None and variable.dtype == np.dtype("S1"):
            chars = variable[:]
            if chars.dtype.kind == "S" and chars.ndim <= 2:
                value = chars.tobytes().decode("utf-8", errors="replace").replace("\x00", " ").strip()
        if value:
            params.append({"name": "ANDI-MS " + key, "value": value, "type": "xsd:string"})
    return params


def write_mzml(stream, source, dataset, mass, intensity, times, slices, args, centroid, progress):
    mode_cv = "centroid spectrum" if centroid else "profile spectrum"
    source_params = ["MS:1002441", {"SHA-1": source_hash(source)}]
    source_params += metadata(dataset, (
        "experiment_title", "experiment_date_time_stamp", "sample_internal_id",
        "source_file_format", "test_ionization_mode", "test_ionization_polarity",
        "test_electron_energy", "experiment_type",
    ))
    config_params = metadata(dataset, ("instrument_model", "instrument_name", "instrument_mfr"))
    input_unit = attribute(intensity, "units")
    intensity_unit = {
        "counts": "number of detector counts",
        "detector counts": "number of detector counts",
        "number of detector counts": "number of detector counts",
        "counts/s": "counts per second",
        "counts per second": "counts per second",
        "percent of base peak": "percent of base peak",
    }.get(input_unit.lower())
    config_params.append({
        "name": "ANDI-MS intensity units",
        "value": input_unit or "unspecified", "type": "xsd:string",
    })
    scan_polarity = polarity(dataset, args.polarity)
    resolver = OBOCache(enabled=False, use_remote=False)
    with MzMLWriter(stream, close=False, vocabulary_resolver=resolver,
                    native_id_format="multiple peak list nativeID format") as writer:
        writer.controlled_vocabularies()
        writer.file_description(
            ["MS1 spectrum", mode_cv],
            [writer.SourceFile(location=source.parent.as_uri(), name=source.name,
                               id="CDF1", params=source_params)],
        )
        writer.software_list([writer.Software(id="converter", version=VERSION,
                                              params=["custom unreleased software tool"])])
        writer.instrument_configuration_list([
            writer.InstrumentConfiguration(
                id="IC1", component_list=[
                    writer.Source(1, ["electron ionization"]),
                    writer.Analyzer(2, ["mass analyzer type"]),
                    writer.Detector(3, ["detector type"]),
                ],
                params=config_params,
            ),
        ])
        writer.data_processing_list([
            writer.DataProcessing([
                writer.ProcessingMethod(order=0, software_reference="converter",
                                        params=["Conversion to mzML"]),
            ], id="DP1"),
        ])
        with writer.run(id="run1", instrument_configuration="IC1",
                        source_file="CDF1"):
            with writer.spectrum_list(count=len(slices), data_processing_method="DP1"):
                for i, (time, region) in enumerate(zip(times, slices)):
                    mz, abundance = points(mass, intensity, region)
                    tic = float(abundance.sum())
                    if not np.isfinite(tic):
                        raise ValueError(f"scan {i + 1}: summed intensity is out of range")
                    spectrum = writer.spectrum(
                        mz, abundance, id=f"index={i}", polarity=scan_polarity,
                        centroided=centroid, encoding=64, compression="zlib",
                        scan_start_time=CVParam(
                            accession="MS:1000016", name="scan start time", ref="PSI-MS",
                            value=float(time), unit_accession="UO:0000010",
                            unit_cv_ref="UO", unit_name="second",
                        ),
                        params=[{"ms level": 1}, "MS1 spectrum",
                                {"total ion current": tic}],
                        intensity_unit=intensity_unit,
                        instrument_configuration_id="IC1",
                    )
                    if intensity_unit is None:
                        # psims otherwise supplies detector counts for a missing unit.
                        intensity_params = spectrum.binary_data_list[1].params
                        for j, param in enumerate(intensity_params):
                            if isinstance(param, dict) and param.get("name") == "intensity array":
                                intensity_params[j] = CVParam(
                                    accession="MS:1000515", name="intensity array", ref="PSI-MS",
                                )
                                break
                        else:
                            raise ValueError("unexpected psims intensity parameter format")
                    spectrum.write(writer.writer)
                    progress("write", i + 1, len(slices))


def cv(element, accession):
    return element.find(f"./{MS}cvParam[@accession='{accession}']")


def verify_spectrum(element, i, time, mz, intensity, centroid):
    if element.get("id") != f"index={i}" or element.get("index") != str(i):
        raise ValueError(f"spectrum {i + 1}: incorrect output index/ID")
    if element.get("defaultArrayLength") != str(len(mz)):
        raise ValueError(f"spectrum {i + 1}: incorrect output point count")
    level = cv(element, "MS:1000511")
    mode = cv(element, "MS:1000127" if centroid else "MS:1000128")
    scan = element.find(f"{MS}scanList/{MS}scan")
    rt = cv(scan, "MS:1000016") if scan is not None else None
    if level is None or level.get("value") != "1" or mode is None:
        raise ValueError(f"spectrum {i + 1}: incorrect output MS level or spectrum mode")
    if rt is None or rt.get("unitAccession") != "UO:0000010" or float(rt.get("value")) != time:
        raise ValueError(f"spectrum {i + 1}: incorrect output retention time")
    arrays = element.findall(f"{MS}binaryDataArrayList/{MS}binaryDataArray")
    if len(arrays) != 2:
        raise ValueError(f"spectrum {i + 1}: expected two binary arrays")
    for accession, expected in (("MS:1000514", mz), ("MS:1000515", intensity)):
        matching = [array for array in arrays if cv(array, accession) is not None]
        if len(matching) != 1:
            raise ValueError(f"spectrum {i + 1}: missing or duplicate binary array")
        array = matching[0]
        payload = array.findtext(f"{MS}binary", default="")
        if (cv(array, "MS:1000523") is None or cv(array, "MS:1000574") is None
                or len(payload) != int(array.get("encodedLength"))):
            raise ValueError(f"spectrum {i + 1}: unexpected binary encoding")
        decoded = np.frombuffer(zlib.decompress(base64.b64decode(payload, validate=True)), "<f8")
        if not np.array_equal(decoded, expected):
            raise ValueError(f"spectrum {i + 1}: binary values differ from CDF")


@lru_cache(maxsize=1)
def indexed_schema():
    return get_schema("indexedmzML")


def validate(path, mass, intensity, times, slices, centroid, progress):
    seen = 0
    tags = (f"{MS}spectrum", f"{MS}spectrumList", f"{MS}indexList", f"{MS}indexListOffset")
    for _, element in etree.iterparse(str(path), events=("end",), tag=tags,
                                      schema=indexed_schema(), no_network=True):
        if element.tag == tags[0]:
            if seen >= len(slices):
                raise ValueError("too many spectra in mzML")
            mz, abundance = points(mass, intensity, slices[seen])
            verify_spectrum(element, seen, times[seen], mz, abundance, centroid)
            seen += 1
            progress("validate", seen, len(slices))
            element.clear()
            while element.getprevious() is not None:
                del element.getparent()[0]
        elif element.tag == tags[1] and element.get("count") != str(len(slices)):
            raise ValueError("incorrect spectrumList count")
        elif element.tag == tags[2]:
            offsets = element.findall(f"./{MS}index[@name='spectrum']/{MS}offset")
            if len(offsets) != seen:
                raise ValueError("incorrect spectrum index length")
            with path.open("rb") as stream:
                for i, offset in enumerate(offsets):
                    stream.seek(int(offset.text))
                    tag = stream.read(256).lstrip().split(b">", 1)[0]
                    if (offset.get("idRef") != f"index={i}" or not tag.startswith(b"<spectrum ")
                            or f'id="index={i}"'.encode() not in tag):
                        raise ValueError(f"spectrum {i + 1}: invalid byte offset")
        elif element.tag == tags[3]:
            with path.open("rb") as stream:
                stream.seek(int(element.text))
                if not stream.read(64).lstrip().startswith(b"<indexList "):
                    raise ValueError("invalid indexList byte offset")
    if seen != len(slices):
        raise ValueError(f"expected {len(slices)} spectra, found {seen}")
    return seen


def convert(source, destination, args, progress):
    with Dataset(source, "r") as dataset:
        mass, intensity, time, slices = layout(dataset, args.index_base)
        times = retention_times(dataset, time, args.time_unit)
        centroid = spectrum_mode(dataset, args.spectrum_mode)
        ionization = attribute(dataset, "test_ionization_mode").lower()
        if ionization and ionization not in {
            "ei", "electron impact", "electron ionization", "electron impact ionization",
            "electron ionisation", "electron impact (ei)", "unknown", "not specified",
        }:
            raise ValueError(f"CDF ionization {ionization!r} conflicts with the EI workflow or is unrecognized")
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".mzML.tmp",
                                         delete=False) as stream:
            temp = Path(stream.name)
            try:
                write_mzml(stream, source, dataset, mass, intensity, times, slices, args, centroid, progress)
                stream.close()
                seen = validate(temp, mass, intensity, times, slices, centroid, progress)
                if args.overwrite:
                    os.replace(temp, destination)
                else:
                    os.link(temp, destination)
                return dataset.data_model, seen, len(mass), times[0], times[-1]
            finally:
                temp.unlink(missing_ok=True)


def inspect(source):
    with Dataset(source, "r") as dataset:
        print(f"{source} [{dataset.data_model}]")
        print("  groups:", ", ".join(dataset.groups) or "-")
        for name, variable in dataset.variables.items():
            print(f"  {name}: {variable.dtype} {variable.dimensions} {variable.shape}"
                  f" units={attribute(variable, 'units')!r}")
        for name in ("units", "experiment_type", "test_ionization_mode", "test_ionization_polarity"):
            print(f"  @{name} = {attribute(dataset, name)!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="CDF files or folders")
    parser.add_argument("-o", "--output-dir", type=Path)
    parser.add_argument("--recursive", action="store_true", help="include subfolders")
    parser.add_argument("--inspect", action="store_true", help="show the CDF layout only")
    parser.add_argument("--time-unit", choices=("s", "ms", "min"), help="override source time units")
    parser.add_argument("--index-base", choices=(0, 1), type=int, default=0)
    parser.add_argument("--spectrum-mode", choices=("auto", "centroid", "profile"), default="auto")
    parser.add_argument("--polarity", choices=("auto", "positive", "negative", "unknown"), default="auto")
    parser.add_argument("--progress", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--overwrite", action="store_true", help="replace output after validation")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if args.output_dir is None and not args.inspect:
        parser.error("--output-dir is required for conversion")
    global np, etree, Dataset, MzMLWriter, OBOCache, get_schema, CVParam
    try:
        import numpy as np
        from netCDF4 import Dataset
        if not args.inspect:
            from lxml import etree
            from psims.controlled_vocabulary import OBOCache
            from psims.mzml import MzMLWriter
            from psims.validation.validator import get_schema
            from psims.xml import CVParam
    except ImportError as exc:
        parser.exit(2, f"{exc}\nInstall dependencies: python -m pip install -r requirements.txt\n")

    sources = {}
    failed = 0
    for item in args.inputs:
        if item.is_dir():
            paths = item.rglob("*") if args.recursive else item.iterdir()
            candidates = sorted(path for path in paths if path.is_file() and path.suffix.lower() == ".cdf")
        else:
            candidates = [item] if item.is_file() and item.suffix.lower() == ".cdf" else []
        if not candidates:
            print(f"FAIL {item}: no CDF files found", file=sys.stderr)
            failed += 1
        for path in candidates:
            sources.setdefault(path.resolve(), path)
    if not sources:
        return 1

    if not args.inspect:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            parser.exit(1, f"FAIL {exc}\n")
    destinations = {}
    for path in sources.values():
        key = path.stem.casefold()
        destinations[key] = destinations.get(key, 0) + 1

    succeeded = 0
    for file_index, (resolved, path) in enumerate(sources.items(), 1):
        previous = None

        def progress(stage, scans=0, total=0):
            nonlocal previous
            percent = scans * 100 // total if total else 0
            if args.progress and (stage, percent) != previous:
                print(f"CDF_PROGRESS\t{file_index}\t{len(sources)}\t{stage}\t{scans}\t{total}",
                      flush=True)
                previous = (stage, percent)

        progress("read")
        try:
            if args.inspect:
                inspect(resolved)
            else:
                destination = args.output_dir / path.with_suffix(".mzML").name
                if destinations[path.stem.casefold()] > 1:
                    raise ValueError("duplicate output name in batch; use separate output folders")
                if destination.exists() and not args.overwrite:
                    raise FileExistsError(f"{destination} exists; use --overwrite to replace")
                model, scans, count, first, last = convert(resolved, destination, args, progress)
                print(f"OK {path} -> {destination} [{model}, {scans} scans, "
                      f"{count} points, RT {first:g}–{last:g} s, verified]", flush=True)
            succeeded += 1
        except Exception as exc:
            print(f"FAIL {path}: {exc}", file=sys.stderr, flush=True)
            failed += 1
        finally:
            progress("done")
    print(f"Summary: {succeeded} succeeded, {failed} failed", flush=True)
    return int(failed != 0)


if __name__ == "__main__":
    sys.exit(main())
