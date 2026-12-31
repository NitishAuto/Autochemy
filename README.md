<div align="center">

<img src="modules/data/autochemy_logo.png" alt="AutoChemy — Automate Computational Chemistry" width="460" />

### *A free, cross-platform computational chemistry suite for preparing, running, analyzing, and visualizing molecular and periodic quantum chemistry workflows — from input generation to publication-ready figures.*

<p>
  <img src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-0f172a?style=for-the-badge" alt="Platforms: Windows, macOS, Linux" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-2563eb?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/Version-2.0-7c3aed?style=for-the-badge" alt="Version 2.0" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Free%20for%20academic%20%26%20non--profit%20use-16a34a?style=for-the-badge" alt="License: free for academic and non-profit use" /></a>
</p>

<p>
  <a href="https://autochemy.xyz"><img src="https://img.shields.io/badge/Website-autochemy.xyz-0f766e?style=flat-square" alt="Website autochemy.xyz" /></a>
  <a href="https://www.youtube.com/watch?v=PWoCmkNO5gs"><img src="https://img.shields.io/badge/YouTube-Installation%20Guide-ef4444?style=flat-square&logo=youtube&logoColor=white" alt="YouTube Installation Guide" /></a>
  <a href="mailto:autochemy.xyz@gmail.com"><img src="https://img.shields.io/badge/Contact-autochemy.xyz%40gmail.com-0ea5e9?style=flat-square&logo=gmail&logoColor=white" alt="Contact autochemy.xyz@gmail.com" /></a>
</p>

<p>
  <a href="#why-autochemy">Highlights</a> •
  <a href="#whats-new-in-20">What's New in 2.0</a> •
  <a href="#choose-your-version">Versions</a> •
  <a href="#modules">Modules</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#the-autochemy-team">The Team</a> •
  <a href="#community--collaboration">Join &amp; Collaborate</a> •
  <a href="#citation">Citation</a> •
  <a href="#disclaimer--license">License</a>
</p>

</div>

---

## Why AutoChemy?

AutoChemy brings everyday quantum chemistry, electronic structure analysis, machine learning, and publication-grade figure generation into a single, cohesive desktop application — built by researchers to help students, educators, and computational chemists spend less time wrestling with scripts and more time on science.

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Unified Molecular &amp; Periodic Workflows</h3>
      <p>Prepare inputs, inspect results, and visualize structures across <strong>ORCA</strong>, <strong>xTB / g-xTB</strong>, <strong>CREST / GOAT</strong>, <strong>TURBOMOLE</strong>, and <strong>ASE</strong> inside one consistent interface.</p>
    </td>
    <td width="50%" valign="top">
      <h3>Publication-Class 2D &amp; 3D Rendering</h3>
      <p>Powered by a native <strong>C++17 accelerated engine</strong> (with automatic NumPy fallback) for studio-lit 3D molecules, SSAO, orbital isosurfaces, PowerPoint 3D (<code>.glb</code>) animations, and ACS-style 2D skeletal structures.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Adaptive &amp; Ergonomic Interface</h3>
      <p>Switch seamlessly between <strong>Beginner</strong> and <strong>Experienced</strong> modes, toggle <strong>Light / Dark</strong> themes, choose the text size (<strong>View > Text size</strong>), customize editor font sizes, and pick up right where you left off with automatic session restore.</p>
    </td>
    <td width="50%" valign="top">
      <h3>Zero-Friction Cross-Platform Setup</h3>
      <p>Unified launchers auto-detect Python, Conda, Miniforge, Anaconda, or <code>.venv</code> on Windows, macOS, and Linux — complemented by a built-in <strong>One-Click xTB / g-xTB Installer</strong> and SSH/SFTP HPC job management.</p>
    </td>
  </tr>
</table>

> **No installation?** Many of the tools also run in your browser at **[autochemy.xyz](https://autochemy.xyz)**. The desktop app on this page has all modules.

---

## What's New in 2.0

**New**
- **A new look** for the whole app, in light and dark.
- **Molecule library:** about 850 ready-made structures that you can search and open in the Molecule Editor.
- **More editing in the Molecule Editor:** change bond lengths, angles and dihedrals by clicking atoms, and show symmetry elements.
- **Programs window:** finds TURBOMOLE, ORCA and Gaussian, checks them, and explains how to install a missing one.
- **Recovery of unsaved work:** AutoChemy saves your open work as you go and keeps earlier versions. Find them under **File > Earlier Versions**.

**Fixed since 1.0**
- Scratch job scripts stop if the scratch folder cannot be created. In 1.0 they could move files that are not part of the job.
- The Methods text states only what the ORCA output says and marks what is missing.
- Gaussian geometries with freeze codes or bohr units are read correctly.
- File names can no longer put commands into job scripts.

> [!IMPORTANT]
> **Coming from 1.0?** Put 2.0 in a new folder, so that your saved projects in `AutoChemy_User_Data` stay untouched, and make your old scratch job scripts again.

The full notes are on the [2.0 release page](https://github.com/NitishAuto/Autochemy/releases/tag/v2.0).

---

## Choose your version

| | **AutoChemy 2.0** (recommended) | **AutoChemy 1.0** (older) |
| :--- | :--- | :--- |
| **Get it** | [Download ZIP](https://github.com/NitishAuto/Autochemy/archive/refs/heads/main.zip) | [Download ZIP](https://github.com/NitishAuto/Autochemy/archive/refs/tags/v1.0.zip) |
| **With git** | `git clone https://github.com/NitishAuto/Autochemy.git` | `git clone --branch v1.0 https://github.com/NitishAuto/Autochemy.git` |
| **What it is** | The current version, with a new look, the molecule library, the Programs window for TURBOMOLE, ORCA and Gaussian, and recovery of unsaved work | The version that was here until December 2026, with the program unchanged |
| **Known problems** | Please [report what you find](https://github.com/NitishAuto/Autochemy/issues) | **Some can move your files or give wrong results.** Read the [list](https://github.com/NitishAuto/Autochemy/blob/v1.0/KNOWN_ISSUES.md) first |
| **License** | [Free for academic and non-profit use](LICENSE) | [Its own license file](https://github.com/NitishAuto/Autochemy/blob/v1.0/LICENSE) |

Keep the two versions in separate folders. Problems are fixed in 2.0 only. Both are also on the [Releases page](https://github.com/NitishAuto/Autochemy/releases).

---

## Modules

### Molecular Workspace

| # | Module | Capabilities |
| :-: | :--- | :--- |
| **1** | **Input Creator** | Guided ORCA input deck builder with Beginner & Experienced modes, functional/basis/solvent presets, geometry tools, and direct handoff to Orbitals and local or HPC job execution. |
| **2** | **Output Viewer** | Interactive ORCA output dashboard featuring summary cards, 3D geometry viewer, optimization convergence plots, IR & UV-Vis spectra, thermochemistry, population analysis, diagnostics, and batch tables. |
| **3** | **Orbitals** | Standalone Frontier Molecular Orbital (HOMO–LUMO) visualizer with clickable energy-level diagrams, synchronized 3D isosurfaces (C++17 Surface-Nets + NumPy fallback), and Gaussian `.cube` / TURBOMOLE `.plt` support. |
| **4** | **Excited State** | Dedicated excited-state / CC2 / TURBOMOLE (`jobex`) analysis suite with read-only run inspection, state-resolved spectra, linked Natural Transition Orbitals (NTOs), offline HTML dashboards, and a dockable/detachable terminal. |
| **5** | **PES Plot** | Interactive Potential Energy Surface & reaction-coordinate profile builder from ORCA outputs, supporting multi-pathway layouts, `+ / −` reagent arrows, custom styling, annotations, and high-resolution export. |
| **6** | **Publication Studio** | CYLview-class native 3D renderer (3-light studio shading, soft cast shadows, SSAO, depth-of-field, crisp outlines), **PowerPoint 3D (`.glb`) static & animated trajectory export** (IRC, NEB, optimization, TS imaginary modes), and a **2D ChemDraw & Slide tab** (ACS 1996 skeletal conversion, CDXML/SVG/PNG, ReShiki bridge, PowerPoint copy/paste). |
| **7** | **DIA** | Distortion–Interaction (Activation-Strain) Analysis along IRC/scan trajectories with automatic fragment detection, ORCA single-point generation, and $\Delta E = \Delta E_{\text{dist}} + \Delta E_{\text{int}}$ plotting. |
| **8** | **Orbital Creator** | Localized orbital & QRO workflows (`orca_loc` / `orca_plot`) for generating Gaussian `.cube` files. |
| **9** | **ML** | Chemistry descriptor regression workbench: CSV loader, feature selection (SIS, distance correlation, mutual information), model training, and evaluation. |
| **10** | **xTB & Conformational Analysis** | Standalone GFN-xTB / g-xTB workflow hub and CREST/GOAT conformational sampling, powered by a built-in **One-Click xTB / g-xTB Installer** for macOS, Windows, and Linux. |
| **11** | **Molecule Editor & Library** *(library new in 2.0)* | 3D editor with 2D sketching and ChemDraw import. Click 2, 3 or 4 atoms to see and change a bond length, angle or dihedral, build with the mouse, and show symmetry elements. A searchable library of about 850 ready-made structures (simple molecules, ions, organic families, rings, ligands, transition metal complexes and isomers, organometallics, biomolecules, medicines and lattices) covers Class 10 to MSc. Sources and checks: [`tools/molecule_library`](tools/molecule_library/README.md). |

### Periodic Workspace & HPC Job Management

| Workspace | Capabilities |
| :--- | :--- |
| **Periodic (`AutoChemy Materials`)** | Embedded ASE-powered structure workspace for periodic and solid-state modeling. |
| **Job Manager (Local & Remote HPC)** | Multi-cluster SSH/SFTP manager (Paramiko) with per-user cluster profiles, live job submission and queue monitoring, remote file browser/downloader, and an embedded terminal (passwords and OTPs are never saved). |

---

## Quick Start

### 1. Prerequisites
- **Python 3.10+** (on launch, AutoChemy's unified launcher automatically discovers Python, Conda/Miniforge/Anaconda, or `.venv` and installs dependencies from [`requirements.txt`](requirements.txt)).

### 2. Get AutoChemy 2.0
[Download the ZIP](https://github.com/NitishAuto/Autochemy/archive/refs/heads/main.zip) and unpack it, or use git:
```bash
git clone https://github.com/NitishAuto/Autochemy.git
cd Autochemy
```

### 3. Launch AutoChemy

| Platform | How to Launch |
| :--- | :--- |
| **Windows** | Double-click `Start AutoChemy.bat` |
| **macOS** | Double-click `Start_AutoChemy.command` (or run `bash ./Start_AutoChemy.sh`) |
| **Linux** | Run `bash ./Start_AutoChemy.sh` (or launch via `AutoChemy.desktop`) |

> [!NOTE]
> **Windows Users:** When you first run `Start AutoChemy.bat`, Windows may show a *"Publisher could not be verified"* security prompt because the script was downloaded from the internet. Uncheck **"Always ask before opening this file"** and click **Run** to proceed.

> [!NOTE]
> The automatic tests pass on macOS and Linux (Rocky Linux 9). Windows was not tested, so please [tell us](https://github.com/NitishAuto/Autochemy/issues) if something does not work there.

### 4. Connect TURBOMOLE, ORCA and Gaussian

AutoChemy writes inputs and reads results. The calculations need one of these programs, which you install yourself.
Press **Programs** in the top bar: AutoChemy looks for all three, lets you choose a folder if one is not found, runs a small
water calculation to check it, and shows how to get and install a missing program. Maintainers copy the guides from the
website with `node tools/export_program_guides.mjs <website folder>`.

> [!TIP]
> - Need **xTB / g-xTB**? Use the built-in **One-Click xTB / g-xTB Installer** directly inside AutoChemy (automatically verified via SHA-256).
> - Prefer a visual walkthrough? Watch the **[Installation Guide Video](https://www.youtube.com/watch?v=PWoCmkNO5gs)**. It was made before 2.0, so the app looks different there.

---

## The AutoChemy Team

<table align="center">
  <tr>
    <td align="center" width="33%" valign="top">
      <img src="docs/assets/team_nitish.png" width="128" alt="Nitish Kumar Singh" /><br /><br />
      <strong>Nitish Kumar Singh</strong><br />
      <sub>Input Creator · PES Plot · xTB · Conformational Analysis · Publication Studio · Orbitals · Excited State</sub>
    </td>
    <td align="center" width="33%" valign="top">
      <img src="docs/assets/team_saurabh.png" width="128" alt="Saurabh Singh Negi" /><br /><br />
      <strong>Saurabh Singh Negi</strong><br />
      <sub>Output Viewer · DIA · Orbital Creator · ML</sub>
    </td>
    <td align="center" width="33%" valign="top">
      <img src="docs/assets/team_anson.png" width="128" alt="Anson Thomas" /><br /><br />
      <strong>Anson Thomas</strong><br />
      <sub>AutoChemy Materials</sub>
    </td>
  </tr>
</table>

---

## Community & Collaboration

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Motivated by Science</h3>
      <p>Built by young researchers to support the scientific community, helping you save time and focus on what matters most: new ideas and science.</p>
    </td>
    <td width="50%" valign="top">
      <h3>Never Settle for Less</h3>
      <p>We are committed to ensuring you never have to compromise on quality or features.</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Feedback &amp; Support</h3>
      <p>We are researchers and learning developers doing our best to improve AutoChemy. If you find any bugs, scientific inaccuracies, or unexpected results, please <a href="https://github.com/NitishAuto/Autochemy/issues">open an issue</a> or email <a href="mailto:autochemy.xyz@gmail.com">autochemy.xyz@gmail.com</a> so we can fix them for everyone.</p>
    </td>
    <td width="50%" valign="top">
      <h3>Share</h3>
      <p>AutoChemy is free for academic and non-profit use, and its source code is public. We would be thrilled to see it used in workshops to teach computational chemistry, or to help researchers save valuable time. Please share it with fellow students, educators, and computational chemists!</p>
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>Join Us</h3>
      <p>We are looking for contributors for testing and development. If you would like to contribute to AutoChemy, join us!<br /><br />Email: <a href="mailto:autochemy.xyz@gmail.com">autochemy.xyz@gmail.com</a></p>
    </td>
    <td width="50%" valign="top">
      <h3>Collaborate with Us</h3>
      <p>Working on an experimental or computational project, or stuck with a system in AutoChemy? Reach out to discuss computational support, consultations, or a research collaboration.<br /><br />Email: <a href="mailto:autochemy.xyz@gmail.com">autochemy.xyz@gmail.com</a></p>
    </td>
  </tr>
</table>

---

## Citation

If AutoChemy helps your research or teaching, please consider citing it in your publications:

```bibtex
@software{autochemy,
  author = {Singh, Nitish Kumar and Negi, Saurabh Singh and Thomas, Anson},
  title  = {{AutoChemy: Computational Chemistry Suite}},
  year   = {2026},
  url    = {https://github.com/NitishAuto/Autochemy}
}
```

---

## Disclaimer & License

> **Scientific Verification Disclaimer:** AutoChemy is developed as an academic and educational project. While every effort is made to ensure scientific accuracy, users should independently verify computational results before using them in research publications.

AutoChemy is **free for academic and non-profit use** under its own license. See [`LICENSE`](LICENSE) for the full terms:
- **Permitted without separate commercial permission:** personal projects, academic and other non-profit research, teaching, training, workshops, educational demonstrations, and sharing copies free of charge under the same license.
- **Commercial use:** requires prior written permission from the copyright holders (**Nitish Kumar Singh** and **Saurabh Singh Negi**) via [`autochemy.xyz@gmail.com`](mailto:autochemy.xyz@gmail.com).
- **Third-party components:** external tools and upstream packages (such as CREST, xTB/g-xTB, and ASE) remain governed by their own respective licenses.
- **Independent project:** AutoChemy is not made or endorsed by the developers of ORCA, xTB, CREST, TURBOMOLE, Gaussian or the other programs it works with. Please cite the programs and methods that you use. The button **Developers & citations** in the app lists them.
