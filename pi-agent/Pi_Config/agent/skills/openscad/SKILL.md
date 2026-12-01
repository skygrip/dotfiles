---
name: openscad
description: 3D parametric CAD and CSG modeling in OpenSCAD (.scad) and BOSL2 with headless CLI rendering, STL/3MF export, and multimodal visual verification.
---

# OpenSCAD & BOSL2 Parametric CSG Modeling Reference

Declarative 3D CAD modeling, BOSL2 relative attachments, headless CLI rendering, and multimodal vision verification for OpenSCAD.

## 1. Headless Compiler, Guardrails & Render Matrix

| Dimension / Trap | Operational Hazard & Behavior | Required Affirmative Protocol |
| :--- | :--- | :--- |
| **Better-Fit Redirect** | AI concept art or photorealistic renders are outside CAD scope | Route concept/photorealistic renders to `image-prompt-builder`; keep `openscad` for printable 3D meshes |
| **SSA Variable Scope** | Compile-time variables shadow only inside inner scopes | Use ternaries (`x = cond ? 10 : 5;`) or comprehensions (`[for (i = [0:5]) i * 10]`) |
| **Transform Semicolon** | Placing a semicolon directly after a transform yields empty geometry | Attach transforms directly to their child geometry: `translate([0, 0, 5]) cube(10);` |
| **Coincident Faces** | Flush cut or join planes cause Z-fighting or disconnected shells | Extend cutters (`translate([0, 0, -0.01]) cylinder(h=h + 0.02, d=d)`) and fuse joins with `overlap=0.5` |
| **FDM Print Clearances** | Nominal CAD dimensions fuse mating parts during slicing | Add `+0.4mm` for loose slip fits, `+0.2mm` for normal fits, and `+0.1mm` for press fits |
| **Global Resolution** | High fixed facet counts freeze previews on complex booleans | Scale curvature adaptively: `$fa = $preview ? 10 : 4; $fs = $preview ? 1.0 : 0.25;` |
| **Windows UTF-8 BOM** | PowerShell 5.1 UTF-8 BOM triggers a line-1 parser error in 2021.01 | Write `.scad` files as ASCII or UTF-8 without BOM before invoking `openscad.com` |
| **Nightly vs 2021.01** | OpenSCAD 2021.01 rejects Manifold and summary CLI flags | If `--backend=manifold` fails with unrecognized option, omit it and `--summary=all`, keeping `--hardwarnings` |

### Compiler Discovery & BOSL2 Library Verification

| Platform | Binary Path | Default BOSL2 Library Path |
| :--- | :--- | :--- |
| **Windows** | `C:\Program Files\OpenSCAD (Nightly)\openscad.com` or `C:\Program Files\OpenSCAD\openscad.com` | `$HOME\Documents\OpenSCAD\libraries\BOSL2` (or `$env:OPENSCADPATH`) |
| **Linux** | `/usr/bin/openscad` or `flatpak run org.openscad.OpenSCAD` | `~/.local/share/OpenSCAD/libraries/BOSL2` (or `$OPENSCADPATH`) |
| **macOS** | `/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD` | `~/Documents/OpenSCAD/libraries/BOSL2` (or `$OPENSCADPATH`) |

Always invoke `openscad.com` on Windows so stdout/stderr stay attached. Verify `BOSL2/std.scad` exists in the default library path or `OPENSCADPATH` before emitting `include <BOSL2/std.scad>`; if absent, immediately fall back to vanilla OpenSCAD (`cube()`, `cylinder()`, `difference()`, `union()`).

## 2. Core DSL & Attachment Matrix

| Feature / Technique | Verified BOSL2 Syntax Pattern | Behavioral Rule / Capability |
| :--- | :--- | :--- |
| **Tag-Based CSG** | `diff() { cuboid(...) { tag("remove") cyl(...); } }` | Declarative subtraction: child tagged `"remove"` cuts parent inside `diff()`. |
| **Face Attachment** | `attach(TOP, BOTTOM, overlap=0.5) cyl(...)` | Orients child along parent face normal and overlaps by `0.5` mm for clean manifold union. |
| **Position & Align** | `position(BACK + TOP)` or `align(TOP, BACK)` | Moves child to parent anchor/edge without rotating; pair with `orient(RIGHT)` if rotation is needed. |
| **Edge Fillets** | `cuboid([w, d, h], rounding=3, edges="Z")` | Rounds selected edges (`"Z"`, `"ALL"`, `[TOP+RIGHT]`); do not mix `rounding` and `chamfer` on one `cuboid()`. |
| **Bottom Bed Chamfer** | `cuboid([w, d, h], chamfer=0.6, edges=BOTTOM)` | Chamfers bottom edges to suppress FDM elephant's foot (for cylinders use `cyl(h=h, d=d, chamfer1=0.6)`). |
| **Linear Distributors** | `xcopies(spacing, n=4) cyl(...)` | Replicates geometry symmetrically along X (`ycopies()` along Y, `grid_copies()` for 2D grids). |
| **Rotary Distributors** | `zrot_copies(n=6, r=20) cyl(...)` | Evenly distributes `n` copies around Z at radius `r`. |
| **Continuous Sweeps** | `path_sweep(circle(r=2), path)` | Sweeps a 2D cross-section along a 3D path or spline. |
| **Hardware Masks** | `screw_hole("M3,10", head="socket", counterbore=true, anchor=TOP)` | Standard clearance/counterbore cutout from `BOSL2/screws.scad` (auto-tagged `"remove"`). |

See [references/bosl2-patterns.md](references/bosl2-patterns.md) for the full multi-part mounting bracket, fastener/nut-trap masks, vanilla fallback, and camera presets.

## 3. Parametric Recipes & Verification

```openscad
include <BOSL2/std.scad>
$fa = $preview ? 10 : 4;
$fs = $preview ? 1.0 : 0.25;

plate = [40, 30, 4];
hole_d = 3.4;  // M3 slip fit (+0.4 mm)
echo(plate_mm=plate, hole_d_mm=hole_d);

diff()
    cuboid(plate, rounding=3, edges="Z", anchor=BOTTOM) {
        tag("remove")
            xcopies(plate.x - 14) ycopies(plate.y - 14)
                cyl(h=plate.z + 1, d=hole_d);
        attach(TOP, BOTTOM, overlap=0.5)
            cyl(h=8, d=12) tag("remove") cyl(h=14, d=5.2);
    }
```

```powershell
# Resolve binary (prefer Nightly for Manifold, else Stable) and check BOSL2 before rendering
$os = @("C:\Program Files\OpenSCAD (Nightly)\openscad.com", "C:\Program Files\OpenSCAD\openscad.com") | Where-Object { Test-Path $_ } | Select-Object -First 1
$nightly = (& $os --help 2>&1) -match "--backend"
$extra = if ($nightly) { @("--backend=manifold", "--summary=all") } else { @() }

# Isometric + top-orthographic PNGs framed dynamically with --autocenter --viewall
& $os --hardwarnings @extra -o part_iso.png --camera=0,0,0,55,0,25,0 --autocenter --viewall --imgsize=1024,768 --colorscheme="Tomorrow Night" part.scad
& $os --hardwarnings @extra -o part_top.png --projection=o --camera=0,0,0,0,0,0,0 --autocenter --viewall --imgsize=1024,768 part.scad

# Export .3mf (compact, unit-aware slicer default) and .stl, then verify non-zero artifacts
& $os --hardwarnings @extra -o part.3mf part.scad
& $os --hardwarnings @extra -o part.stl part.scad
Get-Item part_iso.png, part_top.png, part.3mf, part.stl | Select-Object Name, Length
```

### Multimodal Vision & Geometry Verification Checklist

- **Zero-warning compile:** Always run with `--hardwarnings` and confirm exit code `0` with no undefined-variable or degenerate-geometry warnings on stderr.
- **Manifold & dimension check:** Confirm `Simple: yes` and `Volumes: 2` (1 solid body + exterior space in CGAL) or `--summary=all` manifold/bounding-box stats on Nightly, plus `echo()` clearance readouts.
- **Multi-angle vision audit:** Visually inspect isometric and orthographic (`--projection=o`) PNGs rendered with `--autocenter --viewall` to catch floating shells, colliding bosses, Z-fighting, or inverted cutouts.
- **Production mesh export:** Emit `.3mf` (compact, unit-preserving) alongside `.stl` when requested, and confirm non-zero output sizes before handoff.
