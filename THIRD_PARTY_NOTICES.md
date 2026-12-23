# Third-Party Notices

OptiForge is licensed under the MIT License (see `LICENSE`).

This repository incorporates or interfaces with the following open-source components:

## 1. Embedded Sequential Optical Kernel (`core/optics_kernel/`)
- **Derived from**: [Optiland](https://github.com/optiland/optiland) (`v0.6.2`, pruned sequential subset)
- **Copyright**: Copyright (c) 2024 Kramer Harrison
- **License**: MIT License (full license text preserved in `core/optics_kernel/LICENSE`)
- **Modifications**: Pruned unused modules (`nonsequential`, `visualization`/`vtk`, `iso10110`, `prescription`, `physical_optics`, `diagnostics`, `sources`, `colorimetry`, `ml`, `torch_backend`, `optiland_gui`), relocated namespace under `core.optics_kernel`, replaced `requests` with stdlib `urllib.request`, made `seaborn` optional, and compacted optical glass dispersion records into `core/optics_kernel/database/glass_bundle.json.gz`.

## 2. Optical Material Dispersion Data (`core/optics_kernel/database/`)
- **Source**: [RefractiveIndex.INFO](https://refractiveindex.info/) database (distributed via Optiland)
- **License**: CC0 1.0 Universal (Public Domain Dedication)

## 3. Optional External 3D CAD Sidecar (`sculta`)
- **Project**: [Sculta](https://github.com/wrong-nebula/sculta) (`sculta-3d`, pure Rust headless 3D CAD engine)
- **License**: GNU General Public License v3.0 or later (`GPL-3.0-or-later`)
- **Integration Boundary**: OptiForge does **not** vendor, link, or embed any Sculta source code or binaries. When installed separately by the user, `core/cad/sculta_backend.py` invokes the standalone `sculta` executable strictly as an isolated external CLI subprocess over stdin/stdout/files.
