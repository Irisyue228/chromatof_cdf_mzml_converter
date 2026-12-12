# ChromaTOF Converter

<img src="assets/AppIcon.png" width="96" alt="Muted sage icon with a chromatogram trace">

A macOS app for converting LECO ChromaTOF ANDI-MS NetCDF exports from CDF to indexed mzML. This edition uses the original ChromaTOF Converter interface and conversion engine, with an English interface and a progress bar for writing and verifying scans.

## Run the app

Requires macOS 15 or later on Apple Silicon. Download the macOS ZIP from the release, extract it, and open **ChromaTOF Converter.app**. The packaged app includes its conversion engine. It requires no separate Python installation.

Add files or folders, choose an output folder, and click **Convert**. The progress bar shows the current file and scan during writing and validation. Each discovered file has equal weight in the batch bar, and a failed file counts as processed. The activity log reports successful conversions, scan counts, and failures. **Inspect Structure** displays CDF variables and metadata.

## Build from source

Install Apple Command Line Tools (`xcode-select --install`) and ARM64 Python 3.13. From the repository root, run:

```bash
bash build.command
```

The build creates `dist/ChromaTOF Converter.app` and applies a local ad hoc signature. Distribution signing and notarization are separate steps.

## Data handling

The converter is designed for single-stage GC–EI–MS data. It converts declared retention-time units to seconds, writes m/z and intensity as 64-bit arrays, and validates the indexed mzML structure, spectrum offsets, and scan data before publishing each output. Missing or ambiguous declarations for time units or spectrum representation can be supplied using **Conversion Options** when known. This is the original converter’s behavior. Check its GC–EI–MS assumptions before processing another type of acquisition.

The packaged engine was exercised on synthetic ANDI-MS inputs. Real ChromaTOF exports and end-to-end GUI behavior require separate verification.
