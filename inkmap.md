> built 2026-12-23 21:44 UTC from b61ebbb (main) · inkmap 0.1.10. Details: build_info.json

# index.html.md

# inkmap

Per-pixel foreground coverage for photographed marks.

Given a photo of a printed mark and a **model** of its shape, say — for every pixel —
how much of it is foreground (the mark) and how much is background (the substrate). Not
a boolean mask: a continuous 0–1 area fraction, accurate enough to measure on.

```bash
pip install inkmap
```

```python
import inkmap

coverage = inkmap.foreground("photo.jpg")   # (H, W) float32 in [0, 1]
```

## The idea

Decoding a QR code is a solved problem. Reading text is a solved problem. **Measuring**
the mark itself is not: if you need to know the reflectance, density, or colour of the
printed material — as opposed to what it says — you need to know exactly which pixels
are mark, which are substrate, and which are neither.

The shape is the input, not a special case. A model answers one question — *is this
point, in my own coordinate system, foreground?* — and everything else (locating,
sub-pixel refinement, rasterising, measuring) is written against that one question. So
QR symbols, barcodes, printed letters and arbitrary artwork all go through one pipeline.

```python
from inkmap import models

inkmap.find(photo)                                        # auto-detect QR / barcode
inkmap.find(photo, model=models.text_model("ABC"), quad=q)  # printed text
inkmap.find(photo, model=models.RasterModel(logo), quad=q)  # anything you can draw
inkmap.find(photo, model=models.PolygonModel(outlines), quad=q)   # exact vector shape
```

Writing your own is two members and no base class:

```python
class Disc:
    extent = (20.0, 20.0)      # model space is 20 x 20 units
    feature_size = 10.0        # smallest feature that must be resolved

    def occupancy(self, u, v):                    # vectorised
        return (u - 10) ** 2 + (v - 10) ** 2 < 81

inkmap.find(photo, model=Disc(), quad=corners)
```

## What you get back

```python
ink = inkmap.find("photo.jpg")        # an InkMap, or None

ink.placement.quad                    # (4, 2) corners — a quadrilateral, not a
                                      # rectangle; perspective is expected
ink.placement.transform               # (3, 3) model space -> image pixels
ink.placement.pixels_per_feature      # the resolution figure that governs everything

ink.coverage                          # (H, W) float32 — foreground area fraction
ink.region                            # OUTSIDE / MARGIN / BACKGROUND / FOREGROUND
ink.weight                            # (H, W) float32 — safe-to-measure weighting
```

Then measure:

```python
result = inkmap.measure("photo.jpg", ink)

result.foreground_mean                # sRGB-linearised mean over safe pixels
result.background_mean
result.contrast
result.measurability.ok               # False if this image can't support it
```

`measure` accepts any frame registered to the one you located in, so geometry can be
established once on the sharpest image and reused across exposures, channels or
modalities.

## The three 0–1 channels

Conflating these is the fastest route to a wrong measurement:

|              | what it is                                                           | use it for                                          |
|--------------|----------------------------------------------------------------------|-----------------------------------------------------|
| `coverage`   | **geometric** — fraction of the pixel’s area under foreground        | reporting, print QC, finding mixed pixels           |
| `weight`     | **blur-aware** — coverage eroded by how far the PSF actually reaches | **the only channel that should gate a measurement** |
| `confidence` | **epistemic** — how much to trust the label here                     | quality gating, artefact rejection                  |

If the underlying reality is binary, “probability this pixel is foreground” is
`confidence`. If it isn’t — a pixel genuinely straddling an edge — the degree of
membership is `coverage`. They are different numbers and both are worth having.

Measured on synthetic scenes with exact ground truth, recovering a foreground-only
signal at 6 px per feature:

| pixel selection                               | no blur   | σ=1       | σ=2       | σ=3       |
|-----------------------------------------------|-----------|-----------|-----------|-----------|
| `coverage > 0.5` (what a threshold gives you) | −3.3%     | −12.2%    | −23.3%    | −32.4%    |
| `coverage == 1.0` (geometrically pure)        | −0.0%     | −8.0%     | −19.9%    | −30.1%    |
| **`weight`** (PSF-eroded)                     | **+0.0%** | **−0.2%** | **−0.6%** | **−1.5%** |

Geometric purity is *not* sufficient: blur drags background signal into pixels entirely
under foreground, and that contamination has a different footprint from partial
coverage — so no coverage-based weighting removes it. Only spatial erosion does. See
[docs/validation.md]().

## Terminology

The classes are **foreground** and **background**, never dark/light — appearance
inverts (white-on-black print, reflectance-reversed symbols, inverted imaging), so an
appearance-based name would mean the mark in one image and the substrate in the next.
`Polarity` carries that mapping explicitly:

```python
from inkmap import Polarity
inkmap.find(photo, polarity=Polarity.FOREGROUND_IS_LIGHT)
```

The continuous value is **coverage**, after ISO 12647-2 *area coverage*. Full
cross-field mapping to ISO/IEC 18004, 15415, DIBCO, printing, matting, remote sensing
and medical-imaging vocabulary: [docs/terminology.md]().

## How it works

```default
photograph ──► locate ──► recover model ──► refine transform ──► rasterise ──► erode
```

1. **Locate** — a cascade of `zxing-cpp`, OpenCV’s Aruco-based QR detector and OpenCV’s
   classic detector, plus linear barcodes. On 189 real photographs: zxing 74%, aruco
   68%, OpenCV 43%, **union 80%**. For marks nothing can auto-detect, `inkmap.place()`
   takes the corners from you.
2. **Recover the model** — from a bit-exact rectification where a decoder offers one,
   otherwise sampled from the image. *Never* by re-encoding a decoded payload:
   error-correction level, mask pattern and code-set choices are not recoverable from
   the text, so re-encoding can silently produce a different pattern.
3. **Refine** — align the rendered model to the photograph with ECC. Four locator
   corners are four observations; the model has thousands. Takes corner error from
   ~1 px to **0.02–0.03 px** (4–53× depending on conditions).
4. **Rasterise** — supersample each pixel, back-project through the transform, ask the
   model `occupancy(u, v)`. Exact up to the supersampling rate, and independent of
   lighting. Coverage MAE against exact ground truth is **0.0000–0.0005**.
5. **Erode to a weight** — by ~2× the estimated blur σ, because geometric purity is not
   enough (see the table above).

Decoding is optional throughout. A mark whose material barely deposited will not
decode, and that is exactly the case that must still work.

Sub-pixel geometry turns out to hinge on **three half-pixel conventions agreeing** —
pixel-centre vs pixel-corner rasterisation, the template raster, and the fact that
different locators disagree about what a “corner” is. Getting them wrong cost 50× in
accuracy during development, and none of it is visible on inspection: the mask still
looks like a mask. The diagnostic, if you ever chase this: *if the error grows with the
mark’s rotation angle following `R(d) − d`, the residual `d` is a convention offset, not
noise.*

## How well it works

Validated three ways, because no single way is sufficient — synthetic scenes (exact
ground truth by construction), real photographs (round-trip through an independent
decoder), and DIBCO (hand-labelled per-pixel ink truth).

|                              | detection                           | round-trip geometry   | round-trip when *measurable*   |
|------------------------------|-------------------------------------|-----------------------|--------------------------------|
| **QR** (189 real photos)     | 80%                                 | 77%                   | **96%**                        |
| **Barcode** (56 real photos) | 95%                                 | 48%                   | **89%**                        |
| **Text** (86 real words)     | — (no locator; you supply the quad) | —                     | see below                      |

The conditional matters: **when inkmap judges an image measurable, an independent decoder
confirms the geometry 96% of the time.** Failures concentrate where the library already
says not to trust it.

On **real ink with hand-labelled ground truth** (DIBCO), eroding a *perfect* mask by one
pixel shifts the measured foreground mean by **17% of the foreground/background
contrast** — so the contamination argument is not an artefact of synthetic data.

**Text is the honest weak spot.** Placement works (IoU 0.76 with an image-derived shape)
but a glyph model with the wrong font does not (IoU 0.17). Measured directly: with the
correct font IoU is 0.997–1.000; with a wrong one, 0.46–0.80. For text, pass the actual
font or take the shape from the image.

📄 **[Methods and results]()** ([PDF]())
— the full write-up: approach, algorithms, every number, the datasets, the limits, and a
barcode defect the evaluation caught and forced a fix for (round-trip 5% → 48%).

## Large photographs: locate coarse, refine fine

Locating is a large share of the cost on big frames and scales with pixel count, so `find_all(photo, locate_scale=0.5)` (or `locate(bgr, gray, scale=0.5)`) runs the detectors on an `INTER_AREA`-downscaled copy and maps the placements back to full resolution; refinement then pins them to sub-pixel accuracy as usual, so coverage maps match the full-resolution ones. On a 4000 x 3000 photograph of a page with 8 QR codes, locating took 1,129 ms at full resolution, 288 ms at 0.5 and 152 ms at 0.35, with all 8 codes found and decoded (on a slower 2-core server, a synthetic page of the same size: 11.6 s, 2.5 s and 1.1 s).

Use it when your codes are large in the frame: a code’s modules should still span about 4 px after downscaling (`config.MIN_COARSE_PIXELS_PER_FEATURE`), i.e. 8 px at full resolution for 0.5 and about 11.5 px for 0.35. Below that the module count and pattern read off the small frame go wrong even though the code still decodes (at 2 px a 25 x 25 QR reads as 21 x 21), and refinement cannot repair a wrong model. So, with `full_res_retry=True` (the default), any coarse placement under that floor, or found but not decoded, is re-located on a full-resolution crop around it (`metadata["locate_retry"]` says why). The crops are small, but if every code needs one the speedup is gone, so pick the scale from your smallest code. With `full_res_retry=False`, placements under the floor are kept and marked `metadata["locate_undersampled"] = True`; do not trust their model. Custom locators run on the downscaled frame and must return coordinates in the frame they are given. A code the coarse pass misses entirely is not recovered, so lower the downscaling instead. The default, `None`, locates at full resolution exactly as before.

## Registration marks

Printed targets often carry plain marks with no code to decode: a solid square, or nested-square bullseyes at the corners of a sheet, as on OMR forms. `find_square_marks` finds them and returns each one’s projective centre to a small fraction of a pixel, which is what pose estimation needs:

```python
from inkmap.locate import BULLSEYE_RINGS, find_square_marks

marks = find_square_marks(gray)                 # largest first
for m in marks:
    m.centre, m.sigma_px                        # sub-pixel centre, its typical error
    m.corners                                   # (4, 2), clockwise from the top-left
    m.rings                                     # () for a solid square
bullseyes = [m for m in marks if m.ring_error(BULLSEYE_RINGS) < 0.06]
```

Nested marks are told apart by their ring ratios (bullseye 0.64/0.32, QR finder 5/7 and 3/7), which perspective barely changes. Anything square is a candidate (a QR symbol’s data modules too), so which mark is which on your layout stays with you; marks over 10% of the frame need `max_side_share=`. On synthetic sheets at up to 15% corner perspective and blur ≤ 2 px, the worst centre error is 0.13 px ([validation]()).

## Plain patches

A single printed colour patch on a paper strip has no code and no marks to locate it by. `locate_patch` finds it from a seed point and returns the three things a measurement of the patch against its own paper needs: its interior, clear of the edge; a narrow ring of bare substrate round it; and a verdict on whether to trust them.

```python
regions = inkmap.locate_patch(photo)              # seeded at the frame's centre
regions = inkmap.locate_patch(photo, seed=(x, y))
regions.patch, regions.substrate                  # boolean masks over the frame
regions.ok, regions.notes                         # the verdict, and why not
regions.quad                                      # (4, 2) sub-pixel corners

ink = inkmap.analyze(photo, [regions.placement])[0]   # or: find(photo, locators=["patch"])
inkmap.measure(photo, ink)                        # patch vs the substrate round it
```

The patch is grown from the seed’s CIELAB colour and its sides fitted to the colour edge, so a pale patch on white paper is placed as well as a dark one. The verdict refuses a patch that leaked into the paper, is cut by the frame, or has no paper round it; see [validation](). On flash bursts, seed on an unlit frame: under flash a pale patch clips to white.

## Extending it

```python
inkmap.LOCATORS["mine"] = my_locator          # (bgr, gray) -> list[Placement]
inkmap.find(photo, locators=["mine", "qr_zxing"])
```

Tunable defaults live in `inkmap.config` — supersampling, ECC parameters, erosion
margin, saturation levels — as documented constants rather than inline magic numbers.

## Skills for AI agents

If you drive inkmap from an agent, the shipped skill
[`inkmap-usage`]() is the short version of
everything that is easy to get wrong: choosing a model, the corner-order trap, which of
the three 0–1 channels to use for what, and gating on measurability. Install it with
[`skill`](https://github.com/thorwhalen/skill), or just read it.

## Test data

384 real photographs of marks in the wild — 189 QR, 56 barcodes, 139 printed text —
(CC0 / public domain / CC BY / CC BY-SA), fetched on demand and cached:

```python
from inkmap import corpus

corpus.kinds()                        # {'qr': 189, 'barcode': 56, 'text': 139}
paths = corpus.fetch(kind="barcode")
print(corpus.attribution_text())      # attribution is required for CC BY / CC BY-SA
```

Synthetic scenes with **exact** ground-truth coverage — the only way to validate a 0–1
output, since no photograph comes with per-pixel truth:

```python
from inkmap import synth

scene = synth.render(my_model, perspective=0.05, blur=1.2, glare=0.3, jpeg_quality=80)
scene.image      # the degraded photograph
scene.coverage   # exact ground truth, by construction
```

## Looking at results

Coverage maps look plausible when subtly wrong, so check them:

```python
from inkmap import viz
import cv2

# original | overlay | coverage | weight
cv2.imwrite("check.png", viz.panel(photo, ink))
cv2.imwrite("grid.png", viz.overlay(photo, ink, draw_grid=True))
```

## Install notes

Hard dependencies are `numpy`, `opencv-python-headless` and `zxing-cpp` — all
permissively licensed (BSD / Apache-2.0), all pure wheels, no system libraries.

If you already have `opencv-python` or `opencv-contrib-python`, install with
`--no-deps` and keep yours: all four `opencv-*` distributions provide the same `cv2`
and conflict when more than one is installed.

`segno` is needed only to build a QR for an arbitrary payload (`inkmap[synth]`);
Pillow only for `GlyphModel` (`inkmap[text]`).

Deliberately **not** used: `qrdet` / `qreader`, which are MIT on the tin but depend on
`ultralytics`, which is AGPL-3.0.

## License

MIT


# api.html.md

# API reference

| [`inkmap`](_autosummary/inkmap.html.md#module-inkmap)   | inkmap -- per-pixel foreground coverage for photographed marks.   |
|-------------------------------------------------------------------------|-------------------------------------------------------------------|


# _autosummary/inkmap.html.md

# inkmap

inkmap – per-pixel foreground coverage for photographed marks.

Given a photograph of a printed mark and a *model* of its shape, say for every pixel
how much of it is foreground (the mark) and how much is background (the substrate) –
as a continuous fraction, not a boolean.

The model is the seam. QR symbols, barcodes, printed letters and arbitrary artwork all
go through one pipeline, because all a model has to do is answer “is this point, in my
own coordinate system, foreground?”:

```default
import inkmap
from inkmap import models

inkmap.find(photo)                                        # auto-detect QR/barcode
inkmap.find(photo, model=models.text_model("ABC"), quad=q)  # a printed word
inkmap.find(photo, model=models.RasterModel(art), quad=q)   # anything you can draw
```

The simplest call:

```default
coverage = inkmap.foreground(photo)   # (H, W) float32 in [0, 1]
```

With geometry:

```default
ink = inkmap.find(photo)              # an InkMap, or None
ink.placement.quad                    # (4, 2) corners -- a quadrilateral, not a
                                      # rectangle: perspective is expected
ink.coverage                          # (H, W) float32 area coverage
ink.region                            # OUTSIDE / MARGIN / BACKGROUND / FOREGROUND
ink.weight                            # (H, W) float32 safe-to-measure weighting
```

Measuring:

```default
mask = inkmap.measurement_mask(ink)   # pure pixels, eroded clear of edges
result = inkmap.measure(photo, ink)
result.contrast                       # foreground minus background, linearised
result.measurability.ok               # False if the image cannot support this
```

## Terminology

The two classes are **foreground** and **background**, never dark and light: dark/light
describe appearance, and appearance inverts (white-on-black print, reflectance-reversed
symbols, inverted imaging), so an appearance name would mean the mark in one image and
the substrate in the next. [`Polarity`](_autosummary/inkmap.html.md#inkmap.Polarity) carries that mapping explicitly. The
continuous value is **coverage**, after ISO 12647-2:2013 3.1 *area coverage*. See
`docs/terminology.md`.

### Functions

| [`foreground`](_autosummary/inkmap.html.md#inkmap.foreground)(image, \*\*kwargs)                      | Foreground coverage of the largest mark, `(H, W) float32` in `[0, 1]`.                                                                                                                                                                                                                                                                                         |
|-----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`find`](_autosummary/inkmap.html.md#inkmap.find)(image, \*\*kwargs)                            | The largest mark in `image`, or `None`.                                                                                                                                                                                                                                                                                                                        |
| [`find_all`](_autosummary/inkmap.html.md#inkmap.find_all)(image, \*[, model, quad, locators, ...])  | Find every mark in `image` and compute its foreground coverage.                                                                                                                                                                                                                                                                                                |
| [`place`](_autosummary/inkmap.html.md#inkmap.place)(model, quad, \*[, ...])                      | Place a model at a known quadrilateral -- the universal escape hatch.                                                                                                                                                                                                                                                                                          |
| [`measure`](_autosummary/inkmap.html.md#inkmap.measure)(image, ink_map, \*[, linearize, ...])      | Aggregate `image` over the safe foreground and background pixels of `ink_map`.                                                                                                                                                                                                                                                                                 |
| [`measurement_mask`](_autosummary/inkmap.html.md#inkmap.measurement_mask)(ink_map, \*[, kind, purity, ...]) | Pixels safe to measure: geometrically pure, then eroded clear of edges.                                                                                                                                                                                                                                                                                        |
| [`measurability`](_autosummary/inkmap.html.md#inkmap.measurability)(ink_map, \*[, min_pixels])           | Judge whether a foreground/background measurement can be trusted here.                                                                                                                                                                                                                                                                                         |
| [`srgb_to_linear`](_autosummary/inkmap.html.md#inkmap.srgb_to_linear)(image)                              | Undo the sRGB transfer function, returning float in `[0, 1]`.                                                                                                                                                                                                                                                                                                  |
| [`coverage_map`](_autosummary/inkmap.html.md#inkmap.coverage_map)(model, transform, image_shape, \*)    | Area fraction of each pixel covered by the model's foreground, in `[0, 1]`.                                                                                                                                                                                                                                                                                    |
| [`observed_coverage`](_autosummary/inkmap.html.md#inkmap.observed_coverage)(gray, placement, \*[, ...])      | Apparent coverage read from the photograph itself (Murray-Davies).                                                                                                                                                                                                                                                                                             |
| [`confidence`](_autosummary/inkmap.html.md#inkmap.confidence)(gray, placement, coverage, \*[, ...])   | How much to trust the coverage value at each pixel, in `[0, 1]`.                                                                                                                                                                                                                                                                                               |
| [`measurement_weight`](_autosummary/inkmap.html.md#inkmap.measurement_weight)(coverage, \*[, ...])            | Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.                                                                                                                                                                                                                                                                                            |
| [`refine_placement`](_autosummary/inkmap.html.md#inkmap.refine_placement)(gray, placement)                  | `placement` with its transform refined to sub-pixel accuracy (ECC on `gray`), as `analyze()` does before measuring; the original transform is kept when the refinement fails or scores below [`config.ECC_MIN_CORRELATION`](_autosummary/inkmap.config.html.md#inkmap.config.ECC_MIN_CORRELATION) (`refined` says which, `score` is the correlation). |
| [`find_square_marks`](_autosummary/inkmap.html.md#inkmap.find_square_marks)(gray, \*[, min_side_px, ...])    | Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.                                                                                                                                                                                                                                                                                 |
| [`locate_patch`](_autosummary/inkmap.html.md#inkmap.locate_patch)(image, \*[, seed, seed_share, ...])   | The uniform patch at `seed`, and the ring of substrate just outside it.                                                                                                                                                                                                                                                                                        |

### Classes

| [`InkMap`](_autosummary/inkmap.html.md#inkmap.InkMap)(coverage, region, placement[, ...])        | Per-pixel foreground coverage for one placement, plus the geometry it came from.   |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`Placement`](_autosummary/inkmap.html.md#inkmap.Placement)(model, transform, quad[, locator, ...]) | A located instance of a model: which shape, and where it sits in the image.        |
| [`Region`](_autosummary/inkmap.html.md#inkmap.Region)(\*values)                                  | Four-way pixel classification.                                                     |
| [`Polarity`](_autosummary/inkmap.html.md#inkmap.Polarity)(\*values)                                | Which apparent-brightness state the foreground corresponds to.                     |
| [`Model`](_autosummary/inkmap.html.md#inkmap.Model)(\*args, \*\*kwargs)                         | The shape of a mark, in its own coordinate system.                                 |
| [`Measurement`](_autosummary/inkmap.html.md#inkmap.Measurement)(foreground_mean, foreground_std, ...) | Aggregated signal over foreground and background, with its validity attached.      |
| [`Measurability`](_autosummary/inkmap.html.md#inkmap.Measurability)(ok, pixels_per_feature, ...[, ...]) | Whether a trustworthy measurement is possible on this image at all.                |
| [`SquareMark`](_autosummary/inkmap.html.md#inkmap.SquareMark)(centre, corners, side_px[, ...])       | One square mark found in an image.                                                 |
| [`PatchRegions`](_autosummary/inkmap.html.md#inkmap.PatchRegions)(patch, substrate, region, quad, ok)  | A located patch: masks over the frame, its geometry, and how far to trust them.    |

### *class* inkmap.InkMap(coverage, region, placement, polarity=Polarity.FOREGROUND_IS_DARK, weight=None, blur_sigma=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Per-pixel foreground coverage for one placement, plus the geometry it came from.

`coverage` is *geometric* area coverage: the fraction of each pixel’s area lying
under foreground. It is not an optical/reflectance-derived coverage (which lateral
light scattering in the substrate inflates – the Murray-Davies/Yule-Nielsen
effect), and it is not a probability. See [`confidence()`](_autosummary/inkmap.html.md#inkmap.confidence) for that.

#### background_mask(`*`, threshold=0.5)

Bare-substrate pixels within the mark’s footprint (not the margin).

* **Return type:**
  `ndarray`

#### blur_sigma *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Estimated image blur (px). `nan` means estimation failed – typically because
the modelled shape and the photograph do not correspond.

#### coverage *: ndarray*

(H, W) float32 in [0, 1]. Zero outside the mark.

#### foreground_mask(`*`, threshold=0.5)

Boolean foreground mask by thresholding coverage. Fine for display and
labelling; for anything photometric use [`inkmap.measurement_mask()`](_autosummary/inkmap.html.md#inkmap.measurement_mask)
instead, which accounts for blur.

* **Return type:**
  `ndarray`

#### inside_mask(`*`, margin=False)

Every pixel within the mark’s footprint. With `margin=True`, include the
clear surround as well.

* **Return type:**
  `ndarray`

#### margin_mask()

The clear surround – an alternative reference region.

* **Return type:**
  `ndarray`

#### region *: ndarray*

(H, W) uint8 of [`Region`](_autosummary/inkmap.html.md#inkmap.Region) values.

#### weight *: ndarray | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

(H, W) float32 in [0, 1] – the blur-aware measurement weight, and the **only**
channel that should gate a physical measurement. Coverage is geometric and ignores
the point spread function; confidence is epistemic and says nothing about
partial-area contamination. See [`inkmap.coverage.measurement_weight()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.measurement_weight).

### *class* inkmap.Measurability(ok, pixels_per_feature, blur_sigma, resolution_ratio, n_foreground_pixels, n_background_pixels, reasons=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Whether a trustworthy measurement is possible on this image at all.

#### resolution_ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

`pixels_per_feature / blur_sigma`. Below ~6 the blur is wide relative to the
mark’s smallest feature and no erosion leaves uncontaminated pixels.

### *class* inkmap.Measurement(foreground_mean, foreground_std, foreground_median, background_mean, background_std, background_median, n_foreground, n_background, measurability=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Aggregated signal over foreground and background, with its validity attached.

`measurability` is carried along deliberately: a caller that ignores it has to do
so explicitly.

#### *property* contrast *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground minus background.

#### *property* ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground over background; `nan` when the background reads zero.

#### *property* snr *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Contrast over the pooled standard deviation.

### *class* inkmap.Model(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

The shape of a mark, in its own coordinate system.

Implement this – or just duck-type it – to teach the package a new kind of mark.
Two members are required; `render()` has a working default in
`BaseModel`.

#### *property* extent *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[float](https://docs.python.org/3/builtins/functions.html#float), [float](https://docs.python.org/3/builtins/functions.html#float)]*

`(width, height)` of model space, in the model’s natural units.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Size of the smallest feature that must be resolved, in model units.

A model unit is not a feature. A QR module *is* the smallest feature, so its
feature size is 1. But a glyph rendered onto a 512-cell raster has strokes tens
of cells wide, and a model unit there is far smaller than anything that must be
resolved. Whether an image can support a measurement depends on pixels per
*feature*, not pixels per unit, so this is what makes that judgement portable
across model kinds.

`BaseModel` estimates it from the rendered shape; grid models override
it with the exact value.

#### occupancy(u, v)

Foreground indicator at model coordinates `(u, v)`.

`u` and `v` are float arrays of any matching shape. Returns an array of the
same shape, boolean or float in `[0, 1]`. Points outside [`extent`](_autosummary/inkmap.html.md#inkmap.Model.extent) must
return 0 – callers rely on that to bound the mark.

Must be vectorised: it is called with millions of points.

* **Return type:**
  `ndarray`

### *class* inkmap.PatchRegions(patch, substrate, region, quad, ok, notes=(), seed_lab=(nan, nan, nan), threshold_delta_e=nan, area_share=0.0, rectangularity=0.0, touches_border=False, hole_share=0.0, outline_deviation_px=nan, substrate_px=0, ring_px=(0.0, 0.0))

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located patch: masks over the frame, its geometry, and how far to trust them.

`patch` is the interior, eroded clear of the edge; `substrate` a ring of bare
substrate just outside; `region` the whole patch, uneroded. `quad` is the
patch’s corners, clockwise as seen on screen from the one nearest the image’s
top-left, to a fraction of a pixel when its sides could be fitted (`None` if no
region was found). `ok` is `not notes`.

The rest say why: `seed_lab` the patch colour, `threshold_delta_e` the split
used, `area_share` of the frame, `rectangularity` (region over fitted quad),
`outline_deviation_px` (95th percentile of the outline’s distance from the
fitted sides), `hole_share` (share of the interior not the patch’s colour),
`substrate_px`, and `ring_px` (the ring’s inner and outer distance).

#### *property* placement *: [Placement](_autosummary/inkmap.types.html.md#inkmap.types.Placement) | [None](https://docs.python.org/3/builtins/constants.html#None)*

The patch and its substrate ring as a placement, or `None` without a quad.

The model is the patch as foreground inside a border of background as wide as
the substrate ring’s outer edge, in units of about one pixel. So
`inkmap.analyze()` and [`inkmap.measure()`](_autosummary/inkmap.html.md#inkmap.measure) treat the patch as any other
mark, and `measure` compares the patch with the substrate round it. The
placement’s `quad` is that bordered model’s, not the patch’s: the patch’s own
corners are `quad`. `measure` averages the whole border, background
and all, where `substrate` keeps only its paper-like pixels: on a thin
paper border, measure with `substrate` instead.

### *class* inkmap.Placement(model, transform, quad, locator='', payload=None, refined=False, score=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located instance of a model: which shape, and where it sits in the image.

`transform` is the bridge the whole package is built on – a 3x3 homography from
*model space* (the model’s own units, origin at its top-left) to image pixels. The
quad is just its image under that transform, kept for convenience.

#### locator *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

Which locator strategy produced this.

#### payload *: [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Decoded content, when the locator happened to decode something. Never required:
decoding is not the point, and a barely-deposited mark may locate but not decode.

#### *property* pixels_per_feature *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels across the model’s smallest feature.

**This** is the resolution figure that governs whether a trustworthy
measurement is possible – not [`pixels_per_unit`](_autosummary/inkmap.html.md#inkmap.Placement.pixels_per_unit). A model unit is not a
feature: a QR module is both, but a glyph rendered onto a 512-cell raster has
strokes tens of cells wide, so pixels-per-unit there would understate the real
resolution by that factor and declare every image unmeasurable.

#### *property* pixels_per_unit *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels per model unit.

For a QR symbol a “unit” is one module; for a barcode, one narrow bar; for a
raster model, one raster cell. Use [`pixels_per_feature`](_autosummary/inkmap.html.md#inkmap.Placement.pixels_per_feature) to reason about
whether the image resolves the mark.

#### quad *: ndarray*

(4, 2) float32 image-space corners of the model’s extent, in the *model’s* own
order (its top-left first), not re-sorted into image order. Re-sorting by
coordinate sum/difference – a common idiom – silently mislabels corners once the
mark is rotated past 45 degrees, which rotates the model and corrupts every derived
mask while leaving it looking plausible.

#### score *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Alignment score from refinement, if it ran. A proxy for geometric fit quality.

#### transform *: ndarray*

(3, 3) float64, model coordinates -> image pixels.

#### *property* units_per_pixel *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Model units spanned by one image pixel, averaged over the two axes.

### *class* inkmap.Polarity(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Which apparent-brightness state the foreground corresponds to.

Carried explicitly so that no appearance word ever has to stand in for a physical
class. Flipping this is the supported way to handle inverted print and inverted
imaging, rather than inverting masks at the call site.

#### FOREGROUND_IS_DARK *= 0*

ink absorbs, so the mark reads darker than the substrate.

* **Type:**
  The usual case

#### FOREGROUND_IS_LIGHT *= 1*

the mark reads brighter than the substrate.

* **Type:**
  Reversed

### *class* inkmap.Region(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Four-way pixel classification.

Not a matting *trimap*: a trimap’s third class is “unknown/undecided”, whereas
every class here is a decided statement about location.

#### BACKGROUND *= 2*

Bare substrate within the mark’s footprint.

#### FOREGROUND *= 3*

The mark itself – printed ink, toner, engraving, whatever laid it down.

#### MARGIN *= 1*

The clear surround a mark is specified to have – a QR quiet zone, a barcode
light margin, the whitespace around a glyph. Guaranteed background, contiguous, and
free of edge effects from neighbouring foreground, which often makes it a better
reference region than the background *inside* the mark.

#### OUTSIDE *= 0*

Outside the mark and its margin.

### *class* inkmap.SquareMark(centre, corners, side_px, rings=(), sigma_px=nan, centres=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One square mark found in an image. Coordinates are pixels, `(x, y)`.

`corners` are the outer square’s, clockwise as seen on screen, starting from the
one nearest the image’s top-left. A square has no intrinsic first corner, so that
order is a convention, not an identification. `rings` is the side of each nested
square as a fraction of the outer one, outermost first (empty for a solid mark).
`centres` are the outer square’s centre followed by each nested square’s, each
where that square’s diagonals cross; `centre` is their mean weighted by side,
which for a solid mark is the outer square’s own.

#### ring_error(expected)

Largest difference between these ring ratios and `expected`; inf if unlike.

```pycon
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0, rings=(0.7, 0.4)).ring_error(
...     QR_FINDER_RINGS
... )
0.028...
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0).ring_error(BULLSEYE_RINGS)
inf
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.confidence(gray, placement, coverage, `*`, polarity=Polarity.FOREGROUND_IS_DARK)

How much to trust the coverage value at each pixel, in `[0, 1]`.

Distinct from coverage. Three things erode it, combined multiplicatively:

* **Model/image disagreement** – where the observed value contradicts the modelled
  coverage, one of them is wrong. This is what catches foreground that failed to
  print, a torn label, or a mis-fitted transform.
* **Clipping** – saturated or crushed pixels carry no photometric information.
* **Edge proximity** – mixed pixels are inherently less certain, and their value
  depends on sub-pixel geometry known only to ~0.5 px.

* **Return type:**
  `ndarray`

### inkmap.coverage_map(model, transform, image_shape, `*`, samples=8)

Area fraction of each pixel covered by the model’s foreground, in `[0, 1]`.

Each pixel is probed at `samples**2` sub-positions on a regular grid at sub-pixel
centres; each probe is back-projected into model coordinates and passed to
[`Model.occupancy()`](_autosummary/inkmap.html.md#inkmap.Model.occupancy). The mean is the covered area fraction – ordinary
supersampled area coverage, the same quantity a renderer’s anti-aliasing computes.

Values are quantised to `1/samples**2`, so `samples` sets the accuracy floor.
Only the model’s bounding box is evaluated, so a mark occupying 2% of a 12 MP photo
costs 2% of the work.

* **Return type:**
  `ndarray`

### inkmap.find(image, \*\*kwargs)

The largest mark in `image`, or `None`. See [`find_all()`](_autosummary/inkmap.html.md#inkmap.find_all).

* **Return type:**
  [`InkMap`](_autosummary/inkmap.types.html.md#inkmap.types.InkMap) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### inkmap.find_all(image, `*`, model=None, quad=None, locators=('qr_zxing', 'qr_aruco', 'qr_opencv', 'barcode_zxing'), locate_scale=None, \*\*kwargs)

Find every mark in `image` and compute its foreground coverage.

With `model` and `quad`, skips detection entirely and analyses that one
placement – the path for marks no detector knows about. With neither, runs the
locator cascade (QR and linear barcodes out of the box).

`refine` (default on) aligns the rendered model to the photograph, pinning the
transform to sub-pixel accuracy; it is far more accurate than locator corners alone
and costs a few milliseconds.

`source` picks where coverage comes from: `"modelled"` (default) computes it
from the model – exact and lighting-independent, answering “where should the
foreground be”. `"observed"` reads it from the photograph, answering “where is
the foreground actually”, and so is the one that can see a printing defect.

`locate_scale` (e.g. `0.5`) locates on a downscaled copy of the frame and maps
the placements back – several times faster on large photographs, with refinement
restoring sub-pixel geometry. Codes need about 4 px per module *after* downscaling
(`config.MIN_COARSE_PIXELS_PER_FEATURE`); those below are re-located at full
resolution. `None` (default) locates at full resolution. See
[`inkmap.locate.locate()`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate) (its `scale`). Ignored when `model`/`quad` are given.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`InkMap`](_autosummary/inkmap.types.html.md#inkmap.types.InkMap)]

### inkmap.find_square_marks(gray, `*`, min_side_px=8.0, max_side_share=0.1, polarity=Polarity.FOREGROUND_IS_DARK, dark_share=0.72, min_contrast=6.0, local_window_share=0.12)

Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.

A mark’s outer square must be at least `min_side_px` on a side and at most
`max_side_share` of the frame’s shorter side. Nested marks report their ring
ratios; solid marks report none. `polarity` says whether the marks read darker
than the substrate (the usual case) or brighter.

The foreground is binarised relative to the local mean brightness: a pixel is
foreground when it is darker than `dark_share` of the mean over a window
`local_window_share` of the frame’s shorter side, and darker by at least
`min_contrast` grey levels. The window is widened to stay wider than the largest
mark looked for, since a mark wider than it is hollowed by its own ink.

Anything square is a candidate: a QR symbol’s clusters of data modules and some
printed glyphs come back as solid marks too. Telling the registration marks from
them, by size, ring ratio and layout, is the caller’s.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`SquareMark`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.SquareMark)]

### inkmap.foreground(image, \*\*kwargs)

Foreground coverage of the largest mark, `(H, W) float32` in `[0, 1]`.

All-zero if nothing is found – the one-liner never raises on a miss, so it can be
mapped over a directory. Use [`find()`](_autosummary/inkmap.html.md#inkmap.find) to tell “no mark” from “a mark with no
foreground”.

* **Return type:**
  `ndarray`

### inkmap.locate_patch(image, `*`, seed='centre', seed_share=0.04, min_delta_e=4.0, max_delta_e=25.0, edge_margin_share=0.08, ring_share=(0.02, 0.06), min_area_share=0.01, min_rectangularity=0.85, min_substrate_px=50, min_substrate_lift=1.0, max_substrate_chroma=15.0, min_side_share=0.15, min_edge_step=3.0)

The uniform patch at `seed`, and the ring of substrate just outside it.

`image` is a path, a BGR (or BGRA) array, or a grey array, 8-bit. `seed` is
`"centre"` or an `(x, y)` pixel inside the patch; its colour is the median of a
window `seed_share` of the frame’s shorter side across. Pixels within the Otsu
split of the CIELAB distance to it, clamped to `[min_delta_e, max_delta_e]`, are
candidates, and the connected candidate region at the seed is the patch.

`edge_margin_share` erodes the interior, and `ring_share` places the
substrate ring, both as shares of the patch’s shorter side. The verdict fails, with
a note saying why, when the patch is under `min_area_share` of the frame, less
rectangular than `min_rectangularity` (area over its minimum-area rectangle’s:
where a pale patch leaked into the paper), cut by the frame’s edge, or when the
ring holds under `min_substrate_px` pixels of substrate, substrate no lighter than
the patch by `min_substrate_lift` L\*, or substrate on fewer than three sides
(`min_side_share` of that side’s ring each), or when a side of the patch has no
colour step of `min_edge_step` across it – the sign of a region that leaked into
shaded paper. A failed verdict on a leaked region is retried at a tighter
threshold.

* **Return type:**
  [`PatchRegions`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.PatchRegions)

### inkmap.measurability(ink_map, `*`, min_pixels=50)

Judge whether a foreground/background measurement can be trusted here.

Returning a number quietly biased by 30% is worse than refusing, so this is checked
up front and attached to every [`Measurement`](_autosummary/inkmap.html.md#inkmap.Measurement).

* **Return type:**
  [`Measurability`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurability)

### inkmap.measure(image, ink_map, `*`, linearize=True, flatten=False, margin=None, robust=True)

Aggregate `image` over the safe foreground and background pixels of `ink_map`.

`image` is a path or an array (a float one with `linearize=False`). It need not
be the one the mark was located in: any frame registered to it works, which is the
usual way to measure a different exposure, channel or modality using geometry
established once on the sharpest frame.

`linearize` undoes sRGB encoding first – leave it on for anything from a normal
camera pipeline, off for already-linear data. `flatten` divides out a fitted
illumination field. `robust` reports medians alongside means; on real photographs
they diverge exactly where something is wrong, which makes the pair a free
diagnostic.

* **Return type:**
  [`Measurement`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurement)

### inkmap.measurement_mask(ink_map, `*`, kind='foreground', purity=0.999, margin=None)

Pixels safe to measure: geometrically pure, then eroded clear of edges.

`kind` selects `"foreground"` or `"background"`. `purity` is the coverage
threshold for “pure”; the default demands essentially total coverage, which is the
point – a partially covered pixel biases the mean toward the other class.

This is the mask to use for a measurement. [`InkMap.foreground_mask()`](_autosummary/inkmap.html.md#inkmap.InkMap.foreground_mask) is for
display and for anything that only needs a label.

* **Return type:**
  `ndarray`

### inkmap.measurement_weight(coverage, `*`, blur_sigma=None, radius=None, inside=None, kind='foreground', sigmas=2.0)

Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.

Coverage says a pixel lies entirely under foreground. That is necessary but not
sufficient: the point spread function leaks neighbouring signal into interior
pixels, and that contamination has a different footprint from partial area
coverage – so no coverage-based weighting removes it. The fix is spatial: require
a pixel’s whole neighbourhood to be foreground, out to the radius the blur reaches.

Implemented as grayscale morphological erosion of the coverage map, which is exactly
“the minimum coverage within radius r” – continuous rather than a hard mask, so a
pixel one step from an edge is down-weighted rather than trusted or discarded.

Give either `radius` (pixels, wins if both are given) or `blur_sigma`, from
which the radius is `sigmas * blur_sigma`.

* **Return type:**
  `ndarray`

### inkmap.observed_coverage(gray, placement, `*`, polarity=Polarity.FOREGROUND_IS_DARK, yule_nielsen_n=1.0, percentile=5.0)

Apparent coverage read from the photograph itself (Murray-Davies).

Endmember values are estimated from the mark’s own pixels – its background region
gives the substrate endpoint, its foreground core the solid endpoint – so no
external calibration target is needed. Percentiles rather than extremes, so a
specular highlight cannot define an endpoint.

`yule_nielsen_n` > 1 compensates for lateral light scattering in the substrate,
which otherwise inflates apparent coverage above geometric coverage. n = 1 is plain
Murray-Davies; the right value is substrate- and wavelength-specific and should be
fitted, not guessed.

The result is *apparent*, not geometric, coverage. Do not silently substitute it
for [`coverage_map()`](_autosummary/inkmap.html.md#inkmap.coverage_map).

* **Return type:**
  `ndarray`

### inkmap.place(model, quad, `*`, inclusive_pixel_corners=False, locator='manual', \*\*metadata)

Place a model at a known quadrilateral – the universal escape hatch.

`quad` is four `(x, y)` image points in the *model’s* own corner order: the
point corresponding to model-space `(0, 0)` first, then clockwise. Order matters
and is not inferred: sorting corners by image position silently mislabels them once
the mark is rotated past 45 degrees.

Use this for anything without a decoder – printed letters, logos, engraved marks –
or when you already know where the mark is and only want the coverage machinery.

* **Return type:**
  [`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)

### inkmap.refine_placement(gray, placement)

`placement` with its transform refined to sub-pixel accuracy (ECC on `gray`), as
`analyze()` does before measuring; the original transform is kept when the refinement
fails or scores below [`config.ECC_MIN_CORRELATION`](_autosummary/inkmap.config.html.md#inkmap.config.ECC_MIN_CORRELATION) (`refined` says which, `score`
is the correlation).

Public for callers that locate codes, skip the coverage analysis (a code that is only
decoded and posed, never measured) and still want the pose `analyze()` would give.

* **Return type:**
  [`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)

### inkmap.srgb_to_linear(image)

Undo the sRGB transfer function, returning float in `[0, 1]`.

Averaging pixel values without this is a real error, not a nicety: sRGB values are
perceptually encoded, so the mean of encoded values is not the encoded mean
intensity. Any difference between two exposures compounds it. Apply before any
arithmetic that claims to be about light.

The piecewise IEC 61966-2-1 curve, not the 2.2 power approximation.

* **Return type:**
  `ndarray`

### Modules

| [`locate`](_autosummary/inkmap.locate.html.md#module-inkmap.locate)         | Locators: finding where a model sits in an image.                                            |
|--------------------------------------------------------------------------------------|----------------------------------------------------------------------------------------------|
| [`models`](_autosummary/inkmap.models.html.md#module-inkmap.models)         | Shape models: what the foreground is expected to look like.                                  |
| [`geometry`](_autosummary/inkmap.geometry.html.md#module-inkmap.geometry)     | Model space <-> image space: transforms, and refining them against the photograph.           |
| [`photometry`](_autosummary/inkmap.photometry.html.md#module-inkmap.photometry) | Turning masks into measurements that are actually valid.                                     |
| [`config`](_autosummary/inkmap.config.html.md#module-inkmap.config)         | Tunable defaults, in one place.                                                              |
| [`corpus`](_autosummary/inkmap.corpus.html.md#module-inkmap.corpus)         | The real-photograph test corpus: 384 photographed marks in the wild, from Wikimedia Commons. |
| [`coverage`](_autosummary/inkmap.coverage.html.md#module-inkmap.coverage)     | Per-pixel foreground coverage: the 0..1 value, and which one you want.                       |
| [`synth`](_autosummary/inkmap.synth.html.md#module-inkmap.synth)           | Synthetic scenes with exact ground truth.                                                    |
| [`types`](_autosummary/inkmap.types.html.md#module-inkmap.types)           | The data types the whole package speaks in.                                                  |
| [`viz`](_autosummary/inkmap.viz.html.md#module-inkmap.viz)               | Visual overlays, for checking that a result is actually right.                               |


# _autosummary/inkmap.locate.html.md

# inkmap.locate

Locators: finding where a model sits in an image.

A locator is a plain function `(bgr, gray) -> list[Placement]`, so registering your
own needs no subclassing:

> from inkmap import locate

> locate.LOCATORS[“mine”] = my_locator
> inkmap.find_all(photo, locators=[“mine”, “qr_zxing”])

For the many cases where the mark cannot be auto-detected – a letter, a logo, a shape
with no decoder in the world – [`place()`](_autosummary/inkmap.locate.html.md#inkmap.locate.place) is the universal entry point: you supply
the model and where its corners are, and the rest of the package proceeds identically.
That is the seam that makes this work for “anything the user provides a model for”.

Plain registration marks – solid squares and nested-square bullseyes, which carry no
code to decode – are found by [`find_square_marks()`](_autosummary/inkmap.locate.html.md#inkmap.locate.find_square_marks), which returns their
projective sub-pixel centres rather than placements of a model. A plain printed
patch – a uniform colour rectangle, no code – and the ring of substrate round it are
found by [`locate_patch()`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_patch), seeded at a point inside it.

### Module Attributes

| [`LOCATORS`](_autosummary/inkmap.locate.html.md#inkmap.locate.LOCATORS)   | `LOCATORS["mine"] = my_locator`.   |
|-------------------------------------------------------------|------------------------------------|

### Functions

| [`locate`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate)(bgr, gray, \*[, locators, first_hit, ...])   | Run locator strategies and merge their results, de-duplicating by position.                            |
|------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------|
| [`place`](_autosummary/inkmap.locate.html.md#inkmap.locate.place)(model, quad, \*[, ...])                       | Place a model at a known quadrilateral -- the universal escape hatch.                                  |
| [`validated_scale`](_autosummary/inkmap.locate.html.md#inkmap.locate.validated_scale)(scale)                              | Check a locate scale; `None` means full resolution (and so does `1`).                                  |
| [`locate_qr_opencv`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_qr_opencv)(bgr, gray)                         | OpenCV's classic `QRCodeDetector`.                                                                     |
| [`locate_qr_aruco`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_qr_aruco)(bgr, gray)                          | OpenCV's `QRCodeDetectorAruco` -- finds the finder patterns as Aruco-like markers.                     |
| [`locate_qr_zxing`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_qr_zxing)(bgr, gray)                          | zxing-cpp.                                                                                             |
| [`locate_barcode_zxing`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_barcode_zxing)(bgr, gray)                     | Locate linear barcodes with zxing-cpp and model their bar pattern.                                     |
| [`find_square_marks`](_autosummary/inkmap.locate.html.md#inkmap.locate.find_square_marks)(gray, \*[, min_side_px, ...])     | Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.                         |
| [`quad_centre`](_autosummary/inkmap.locate.html.md#inkmap.locate.quad_centre)(corners)                                | Where the diagonals of a quadrilateral cross: the projective centre of a square.                       |
| [`ring_ratios`](_autosummary/inkmap.locate.html.md#inkmap.locate.ring_ratios)(outer_area, inner_areas)                | Side ratios of nested squares from their areas: `sqrt(inner / outer)`.                                 |
| [`locate_patch`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_patch)(image, \*[, seed, seed_share, ...])    | The uniform patch at `seed`, and the ring of substrate just outside it.                                |
| [`locate_patch_centre`](_autosummary/inkmap.locate.html.md#inkmap.locate.locate_patch_centre)(bgr, gray)                      | A [`LOCATORS`](_autosummary/inkmap.locate.html.md#inkmap.locate.LOCATORS) strategy: the patch at the frame's centre. |

### Classes

| [`SquareMark`](_autosummary/inkmap.locate.html.md#inkmap.locate.SquareMark)(centre, corners, side_px[, ...])      | One square mark found in an image.                                              |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------|
| [`PatchRegions`](_autosummary/inkmap.locate.html.md#inkmap.locate.PatchRegions)(patch, substrate, region, quad, ok) | A located patch: masks over the frame, its geometry, and how far to trust them. |

### inkmap.locate.LOCATORS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[str](https://docs.python.org/3/builtins/stdtypes.html#str), [Callable](https://docs.python.org/3/library/typing.html#typing.Callable)[[ndarray, ndarray], [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[Placement](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]]]* *= {'barcode_zxing': <function locate_barcode_zxing>, 'patch': <function locate_patch_centre>, 'qr_aruco': <function locate_qr_aruco>, 'qr_opencv': <function locate_qr_opencv>, 'qr_zxing': <function locate_qr_zxing>}*

`LOCATORS["mine"] = my_locator`.

* **Type:**
  Registry of locator strategies. Add your own

### *class* inkmap.locate.PatchRegions(patch, substrate, region, quad, ok, notes=(), seed_lab=(nan, nan, nan), threshold_delta_e=nan, area_share=0.0, rectangularity=0.0, touches_border=False, hole_share=0.0, outline_deviation_px=nan, substrate_px=0, ring_px=(0.0, 0.0))

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located patch: masks over the frame, its geometry, and how far to trust them.

`patch` is the interior, eroded clear of the edge; `substrate` a ring of bare
substrate just outside; `region` the whole patch, uneroded. `quad` is the
patch’s corners, clockwise as seen on screen from the one nearest the image’s
top-left, to a fraction of a pixel when its sides could be fitted (`None` if no
region was found). `ok` is `not notes`.

The rest say why: `seed_lab` the patch colour, `threshold_delta_e` the split
used, `area_share` of the frame, `rectangularity` (region over fitted quad),
`outline_deviation_px` (95th percentile of the outline’s distance from the
fitted sides), `hole_share` (share of the interior not the patch’s colour),
`substrate_px`, and `ring_px` (the ring’s inner and outer distance).

#### *property* placement *: [Placement](_autosummary/inkmap.types.html.md#inkmap.types.Placement) | [None](https://docs.python.org/3/builtins/constants.html#None)*

The patch and its substrate ring as a placement, or `None` without a quad.

The model is the patch as foreground inside a border of background as wide as
the substrate ring’s outer edge, in units of about one pixel. So
`inkmap.analyze()` and [`inkmap.measure()`](_autosummary/inkmap.html.md#inkmap.measure) treat the patch as any other
mark, and `measure` compares the patch with the substrate round it. The
placement’s `quad` is that bordered model’s, not the patch’s: the patch’s own
corners are `quad`. `measure` averages the whole border, background
and all, where `substrate` keeps only its paper-like pixels: on a thin
paper border, measure with `substrate` instead.

### *class* inkmap.locate.SquareMark(centre, corners, side_px, rings=(), sigma_px=nan, centres=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One square mark found in an image. Coordinates are pixels, `(x, y)`.

`corners` are the outer square’s, clockwise as seen on screen, starting from the
one nearest the image’s top-left. A square has no intrinsic first corner, so that
order is a convention, not an identification. `rings` is the side of each nested
square as a fraction of the outer one, outermost first (empty for a solid mark).
`centres` are the outer square’s centre followed by each nested square’s, each
where that square’s diagonals cross; `centre` is their mean weighted by side,
which for a solid mark is the outer square’s own.

#### ring_error(expected)

Largest difference between these ring ratios and `expected`; inf if unlike.

```pycon
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0, rings=(0.7, 0.4)).ring_error(
...     QR_FINDER_RINGS
... )
0.028...
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0).ring_error(BULLSEYE_RINGS)
inf
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.locate.find_square_marks(gray, `*`, min_side_px=8.0, max_side_share=0.1, polarity=Polarity.FOREGROUND_IS_DARK, dark_share=0.72, min_contrast=6.0, local_window_share=0.12)

Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.

A mark’s outer square must be at least `min_side_px` on a side and at most
`max_side_share` of the frame’s shorter side. Nested marks report their ring
ratios; solid marks report none. `polarity` says whether the marks read darker
than the substrate (the usual case) or brighter.

The foreground is binarised relative to the local mean brightness: a pixel is
foreground when it is darker than `dark_share` of the mean over a window
`local_window_share` of the frame’s shorter side, and darker by at least
`min_contrast` grey levels. The window is widened to stay wider than the largest
mark looked for, since a mark wider than it is hollowed by its own ink.

Anything square is a candidate: a QR symbol’s clusters of data modules and some
printed glyphs come back as solid marks too. Telling the registration marks from
them, by size, ring ratio and layout, is the caller’s.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`SquareMark`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.SquareMark)]

### inkmap.locate.locate(bgr, gray, `*`, locators=('qr_zxing', 'qr_aruco', 'qr_opencv', 'barcode_zxing'), first_hit=False, scale=None, full_res_retry=True)

Run locator strategies and merge their results, de-duplicating by position.

Strategies are tried in order. With `first_hit=True` the cascade stops at the
first strategy that finds anything – cheaper, and usually right when you know there
is one mark. Otherwise every strategy runs and results merge, which is what earns
the recall when an image holds several marks that no single detector finds all of.

**Coarse-to-fine.** `scale` (`0 < scale <= 1`) runs the cascade on a copy of the
frame downscaled by that factor (`cv2.INTER_AREA`), then maps every placement back
to full-resolution pixels. Locating costs roughly in proportion to pixel count, so
on a 4000 x 3000 photograph 0.5 is about 4x faster and 0.35 about 7x. `None` (the
default) or `1` locate at full resolution, exactly as without the argument.

Every locator – a registered name or your own callable – is handed the
*downscaled* `bgr` and `gray` (and, on a retry, a full-resolution crop), and
must return placements in the coordinates of the frame it was given; mapping them
back to the full frame is done here. A locator that bakes in absolute pixel sizes
or positions will misbehave under `scale`.

The mapping is one affine `A` (small -> full pixels), in the pixel-centre
convention `cv2.resize` uses, `x_full = (x_small + 0.5) / scale - 0.5`, applied
to both `quad` and `transform` (`A @ transform`). Locator name and payload are
kept; `metadata["locate_scale"]` records the scale used. Corner conventions differ
by locator (OpenCV’s are inclusive pixel indices, zxing’s are the continuous outer
boundary), so a locator’s own half-pixel bias is magnified by `1 / scale` on the
way up – a pixel or so at 0.5. That does not matter downstream when
`inkmap.analyze()` refines (its default), which pins the transform to sub-pixel
accuracy at full resolution anyway.

**The model is the fragile part, not the geometry.** Locators read the model off
the frame they are given – a QR’s module count and module matrix, a barcode’s bar
pattern – and refinement cannot repair a wrong model, it only fits its geometry.
Below about `config.MIN_COARSE_PIXELS_PER_FEATURE` (4) pixels per module in the
downscaled frame those reads go wrong while the code still decodes: a 25 x 25 QR
read as 21 x 21, or tens of flipped modules. So, with `full_res_retry` (default
on; only meaningful with `scale < 1`), a coarse placement is re-located on a
padded full-resolution crop around it when either its `payload` is `None` (found
but not decoded – typically a small, far-away code) or its pixels per feature in
the downscaled frame are under that floor. The full-resolution result replaces it
(`metadata["locate_retry"]` names the reason, `"undecoded"` or
`"undersampled"`, and `locate_scale` becomes 1.0). Crops are small, so this
costs little; pick `scale` so your codes clear the floor (at 0.5, 8 px per module
at full resolution) and it never triggers. A coarse placement under the floor that
is kept anyway – `full_res_retry=False`, or the crop found nothing – carries
`metadata["locate_undersampled"] = True`: treat its model as unreliable. A mark
the coarse pass misses entirely is not recovered: lower the downscaling instead.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.locate_barcode_zxing(bgr, gray)

Locate linear barcodes with zxing-cpp and model their bar pattern.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.locate_patch(image, `*`, seed='centre', seed_share=0.04, min_delta_e=4.0, max_delta_e=25.0, edge_margin_share=0.08, ring_share=(0.02, 0.06), min_area_share=0.01, min_rectangularity=0.85, min_substrate_px=50, min_substrate_lift=1.0, max_substrate_chroma=15.0, min_side_share=0.15, min_edge_step=3.0)

The uniform patch at `seed`, and the ring of substrate just outside it.

`image` is a path, a BGR (or BGRA) array, or a grey array, 8-bit. `seed` is
`"centre"` or an `(x, y)` pixel inside the patch; its colour is the median of a
window `seed_share` of the frame’s shorter side across. Pixels within the Otsu
split of the CIELAB distance to it, clamped to `[min_delta_e, max_delta_e]`, are
candidates, and the connected candidate region at the seed is the patch.

`edge_margin_share` erodes the interior, and `ring_share` places the
substrate ring, both as shares of the patch’s shorter side. The verdict fails, with
a note saying why, when the patch is under `min_area_share` of the frame, less
rectangular than `min_rectangularity` (area over its minimum-area rectangle’s:
where a pale patch leaked into the paper), cut by the frame’s edge, or when the
ring holds under `min_substrate_px` pixels of substrate, substrate no lighter than
the patch by `min_substrate_lift` L\*, or substrate on fewer than three sides
(`min_side_share` of that side’s ring each), or when a side of the patch has no
colour step of `min_edge_step` across it – the sign of a region that leaked into
shaded paper. A failed verdict on a leaked region is retried at a tighter
threshold.

* **Return type:**
  [`PatchRegions`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.PatchRegions)

### inkmap.locate.locate_patch_centre(bgr, gray)

A [`LOCATORS`](_autosummary/inkmap.locate.html.md#inkmap.locate.LOCATORS) strategy: the patch at the frame’s centre.

Registered as `"patch"` but not in the default cascade, so
`inkmap.find(photo, locators=["patch"])` opts in. Returns nothing unless the
verdict is `ok`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.locate_qr_aruco(bgr, gray)

OpenCV’s `QRCodeDetectorAruco` – finds the finder patterns as Aruco-like
markers. Notably more robust than the classic detector on real photographs.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.locate_qr_opencv(bgr, gray)

OpenCV’s classic `QRCodeDetector`. Corners are inclusive pixel indices.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.locate_qr_zxing(bgr, gray)

zxing-cpp. Highest recall of the three, and its corners are the continuous outer
boundary (spanning exactly `N * scale`), not inclusive pixel indices.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.place(model, quad, `*`, inclusive_pixel_corners=False, locator='manual', \*\*metadata)

Place a model at a known quadrilateral – the universal escape hatch.

`quad` is four `(x, y)` image points in the *model’s* own corner order: the
point corresponding to model-space `(0, 0)` first, then clockwise. Order matters
and is not inferred: sorting corners by image position silently mislabels them once
the mark is rotated past 45 degrees.

Use this for anything without a decoder – printed letters, logos, engraved marks –
or when you already know where the mark is and only want the coverage machinery.

* **Return type:**
  [`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)

### inkmap.locate.quad_centre(corners)

Where the diagonals of a quadrilateral cross: the projective centre of a square.

`corners` must be in cyclic order (either direction). `None` if degenerate.

```pycon
>>> quad_centre([(0, 0), (4, 0), (4, 2), (0, 2)])
(2.0, 1.0)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`float`](https://docs.python.org/3/builtins/functions.html#float)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### inkmap.locate.ring_ratios(outer_area, inner_areas)

Side ratios of nested squares from their areas: `sqrt(inner / outer)`.

```pycon
>>> ring_ratios(100.0, (64.0, 16.0))
(0.8, 0.4)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### inkmap.locate.validated_scale(scale)

Check a locate scale; `None` means full resolution (and so does `1`).

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float) | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### Modules

| [`barcode`](_autosummary/inkmap.locate.barcode.html.md#module-inkmap.locate.barcode)   | Locating linear (1-D) barcodes.                                                           |
|-----------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------|
| [`marks`](_autosummary/inkmap.locate.marks.html.md#module-inkmap.locate.marks)       | Find square registration marks: solid squares and nested squares, sub-pixel.              |
| [`patch`](_autosummary/inkmap.locate.patch.html.md#module-inkmap.locate.patch)       | Locate a plain printed patch -- a uniform colour rectangle -- and the substrate round it. |
| [`qr`](_autosummary/inkmap.locate.qr.html.md#module-inkmap.locate.qr)             | Locating QR symbols: a cascade of interchangeable strategies.                             |


# _autosummary/inkmap.locate.barcode.html.md

# inkmap.locate.barcode

Locating linear (1-D) barcodes.

Geometry comes from zxing-cpp, which handles EAN-13/8, UPC-A/E, Code 128, Code 39,
Code 93, ITF, Codabar and DataBar. The *bar pattern* is then read off the image rather
than re-encoded from the decoded text, for the same reason as QR: encoders make choices
(Code 128 code-set switching, check-digit placement, ITF padding) that the decoded
string does not pin down, so re-encoding can silently produce a different pattern.

Reading it from the image needs the module width – the narrowest bar. That is
estimated from the run lengths of the thresholded profile, which is what a real decoder
does, and it is the one number that turns a picture of stripes into a model.

### Functions

| [`locate_barcode_zxing`](_autosummary/inkmap.locate.barcode.html.md#inkmap.locate.barcode.locate_barcode_zxing)(bgr, gray)           | Locate linear barcodes with zxing-cpp and model their bar pattern.   |
|--------------------------------------------------------------------------------------------|----------------------------------------------------------------------|
| [`profile_to_bars`](_autosummary/inkmap.locate.barcode.html.md#inkmap.locate.barcode.profile_to_bars)(profile, \*[, n_modules]) | Quantise a 1-D profile into a bar pattern.                           |

### inkmap.locate.barcode.locate_barcode_zxing(bgr, gray)

Locate linear barcodes with zxing-cpp and model their bar pattern.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.barcode.profile_to_bars(profile, `*`, n_modules=None)

Quantise a 1-D profile into a bar pattern.

Returns `(bars, module_px)`. Thresholds at the midpoint of the profile’s range,
per ISO/IEC 15416 3.5. `n_modules` pins the module count when the symbology fixes
it; otherwise the module width is fitted from the run lengths.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[`ndarray`, [`float`](https://docs.python.org/3/builtins/functions.html#float)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)


# _autosummary/inkmap.locate.marks.html.md

# inkmap.locate.marks

Find square registration marks: solid squares and nested squares, sub-pixel.

The other locators here find marks that have a decoder. Printed targets also carry
plain registration marks – a solid square, or a bullseye of nested squares at each
corner of a sheet, as on OMR forms – and pose estimation needs their centres to a small
fraction of a pixel. [`find_square_marks()`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.find_square_marks) finds them:

```default
from inkmap.locate import BULLSEYE_RINGS, find_square_marks

marks = find_square_marks(gray)
bullseyes = [m for m in marks if m.ring_error(BULLSEYE_RINGS) < 0.06]
bullseyes[0].centre, bullseyes[0].sigma_px
```

It knows what a square mark looks like, not which mark is which on a particular layout:
naming them, by ring ratio and by where they sit relative to each other, is the
caller’s.

A **nested** mark is a foreground square holding a background square holding a
foreground square. A bullseye (rings at 0.64 and 0.32 of the side) and a QR symbol’s
finder pattern (7:5:3 modules) are both of this kind, and they are told apart by their
ring ratios, which perspective barely changes. A **solid** mark is a foreground square
with nothing inside it, and reports no rings.

**Centres are projective.** The centre of a square seen in perspective is where its
image’s diagonals cross, not the centroid of its pixels, which is pulled towards the
near side. Each side is fitted as a line to its contour points, the corners are the
lines’ intersections, and the centre is where the diagonals cross. The sides are
placed on the grey image’s mid-level edge, not on the binarised outline, so the
threshold does not move them: one that grew the foreground would move all four sides
out alike, which leaves the diagonals’ crossing in place for a square seen head-on but
not for one in strong perspective. The mid-level edge is exact for a linear sensor
response; a gamma-encoded image moves a blurred edge a little (a worst centre error of
0.16 px was measured at strong perspective and blur 2 px with gamma 1/2.2).

**Uncertainty.** Each mark carries `sigma_px`, an estimate of how far its centre is
from the truth: the scatter of the side fits over the square root of the points per
side, combined, for a nested mark, with the disagreement between its squares’ centres
(its centre is their side-weighted mean, since perspective maps them to one point),
and for a solid mark, which has nothing to disagree with, with a fixed floor for the
biases the fit cannot see. Both are calibrated on synthetic sheets so that the median
centre error is about `sigma_px`; the tail is heavier than a Gaussian’s (one mark in
twenty is off by 3-6 sigma), so weigh marks by it, but do not gate on it. A mark cut by
the frame’s edge is dropped, never measured.

**Limits.** Each ring must be several blur widths across to survive binarisation: at
blur 1.5 px a bullseye needs roughly 40 px or more, a solid square 10 px. Marks over
`max_side_share` of the frame (10% by default) are not looked for; raising it widens
the local-mean window with it, which tolerates uneven lighting less well. A disc under
about 10 px radius fits four lines as well as a square of its size does, so it cannot
be told from one. Anything square is a candidate, so a QR symbol’s clusters of data
modules come back as small solid marks.

### Module Attributes

| [`BULLSEYE_RINGS`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.BULLSEYE_RINGS)   | background at 0.64, foreground at 0.32.                                           |
|-------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`QR_FINDER_RINGS`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.QR_FINDER_RINGS)  | 7 modules of foreground, 5 of background, 3 of foreground (ISO/IEC 18004 §6.3.3). |

### Functions

| [`find_square_marks`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.find_square_marks)(gray, \*[, min_side_px, ...])   | Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.   |
|----------------------------------------------------------------------------------------------------|----------------------------------------------------------------------------------|
| [`ring_ratios`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.ring_ratios)(outer_area, inner_areas)              | Side ratios of nested squares from their areas: `sqrt(inner / outer)`.           |
| [`quad_centre`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.quad_centre)(corners)                              | Where the diagonals of a quadrilateral cross: the projective centre of a square. |

### Classes

| [`SquareMark`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.SquareMark)(centre, corners, side_px[, ...])   | One square mark found in an image.   |
|------------------------------------------------------------------------------------------------|--------------------------------------|

### inkmap.locate.marks.BULLSEYE_RINGS *= (0.64, 0.32)*

background at
0.64, foreground at 0.32.

* **Type:**
  Side of each inner square of a bullseye as a fraction of the outer

### inkmap.locate.marks.QR_FINDER_RINGS *= (0.7142857142857143, 0.42857142857142855)*

7 modules of foreground, 5 of background, 3 of foreground
(ISO/IEC 18004 §6.3.3).

* **Type:**
  A QR finder pattern

### *class* inkmap.locate.marks.SquareMark(centre, corners, side_px, rings=(), sigma_px=nan, centres=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One square mark found in an image. Coordinates are pixels, `(x, y)`.

`corners` are the outer square’s, clockwise as seen on screen, starting from the
one nearest the image’s top-left. A square has no intrinsic first corner, so that
order is a convention, not an identification. `rings` is the side of each nested
square as a fraction of the outer one, outermost first (empty for a solid mark).
`centres` are the outer square’s centre followed by each nested square’s, each
where that square’s diagonals cross; `centre` is their mean weighted by side,
which for a solid mark is the outer square’s own.

#### ring_error(expected)

Largest difference between these ring ratios and `expected`; inf if unlike.

```pycon
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0, rings=(0.7, 0.4)).ring_error(
...     QR_FINDER_RINGS
... )
0.028...
>>> SquareMark((0, 0), np.zeros((4, 2)), 10.0).ring_error(BULLSEYE_RINGS)
inf
```

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.locate.marks.find_square_marks(gray, `*`, min_side_px=8.0, max_side_share=0.1, polarity=Polarity.FOREGROUND_IS_DARK, dark_share=0.72, min_contrast=6.0, local_window_share=0.12)

Every solid or nested square mark in `gray` (2-D, 0-255 scale), largest first.

A mark’s outer square must be at least `min_side_px` on a side and at most
`max_side_share` of the frame’s shorter side. Nested marks report their ring
ratios; solid marks report none. `polarity` says whether the marks read darker
than the substrate (the usual case) or brighter.

The foreground is binarised relative to the local mean brightness: a pixel is
foreground when it is darker than `dark_share` of the mean over a window
`local_window_share` of the frame’s shorter side, and darker by at least
`min_contrast` grey levels. The window is widened to stay wider than the largest
mark looked for, since a mark wider than it is hollowed by its own ink.

Anything square is a candidate: a QR symbol’s clusters of data modules and some
printed glyphs come back as solid marks too. Telling the registration marks from
them, by size, ring ratio and layout, is the caller’s.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`SquareMark`](_autosummary/inkmap.locate.marks.html.md#inkmap.locate.marks.SquareMark)]

### inkmap.locate.marks.quad_centre(corners)

Where the diagonals of a quadrilateral cross: the projective centre of a square.

`corners` must be in cyclic order (either direction). `None` if degenerate.

```pycon
>>> quad_centre([(0, 0), (4, 0), (4, 2), (0, 2)])
(2.0, 1.0)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`float`](https://docs.python.org/3/builtins/functions.html#float)] | [`None`](https://docs.python.org/3/builtins/constants.html#None)

### inkmap.locate.marks.ring_ratios(outer_area, inner_areas)

Side ratios of nested squares from their areas: `sqrt(inner / outer)`.

```pycon
>>> ring_ratios(100.0, (64.0, 16.0))
(0.8, 0.4)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]


# _autosummary/inkmap.locate.patch.html.md

# inkmap.locate.patch

Locate a plain printed patch – a uniform colour rectangle – and the substrate round it.

The other locators start from something with a decoder or from a quad you supply. A
single printed colour patch on a paper strip has neither: no code, no registration
marks, an arbitrary background. To measure the patch against its own paper, a caller
needs three things, and [`locate_patch()`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.locate_patch) returns them:

```default
import inkmap

regions = inkmap.locate_patch(photo)            # seeded at the frame's centre
regions = inkmap.locate_patch(photo, seed=(x, y))
regions.patch, regions.substrate, regions.ok, regions.notes
```

- `patch`: the patch’s interior, eroded clear of its blurred edge;
- `substrate`: a narrow ring of bare substrate just outside it;
- `ok` and `notes`: whether to trust them, and if not, why.

`regions.quad` is the patch’s four corners to a fraction of a pixel, and
`regions.placement` the same as a [`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement), so the rest of
inkmap (`analyze`, `measure`) works on a patch unchanged.

**How.** The patch colour is the median CIELAB colour of a small window round the
seed. Every pixel’s distance to it is split by Otsu’s threshold (clamped to a Delta E
range), and the connected region holding the seed window is kept, closed and filled.
Its sides are then fitted to the *colour* edge – the mid-level crossing of that
Delta E image – so a pale patch on white paper, whose lightness barely differs from
the paper’s, is placed as precisely as a dark one.

**Substrate.** The ring lies between two distances from the patch, scaled to the
patch’s own size, and keeps only its light, low-chroma pixels: a thin paper border is
easily overshot onto the background, which is why the ring is narrow by default. The
paper must also be lighter than the patch, and be found on at least three of its four
sides.

**The verdict** fails, with a note saying why, on a patch that is too small, cut by
the frame, without substrate on three sides, or that is not the shape and colour of a
printed patch: an outline straying from the fitted sides (a leak, a rounded corner), no
colour step across a side (a leak into shaded paper), two colours in the region or a
large blob of another one inside it (a seed near the patch’s edge or on the paper). On
a failed verdict the region is split again at a tighter threshold, which is how a pale
patch on white paper is found at all; if no split passes, the first answer is returned
with the last split’s reason appended. Text, specks or glare on the patch are left out
of `PatchRegions.patch`; ring pixels not of the paper’s colour (a neighbouring
light patch) are left out of `PatchRegions.substrate`.

**Limits.** The patch colour is one global seed colour, so strong uneven light defeats
a pale patch: with lightness falling 40% across the frame, a patch a Delta E of ~10
from its paper is mostly refused (correctly, but refused). Coloured paper is refused
too. Corners are good to about 0.3 px at blur up to 1.5 px, pale patches included
(`python scripts/validate.py patch`). A 4000 x 3000 frame takes about 1.5 s.

**On flash bursts,** seed on an unlit frame (or the median of the unlit frames): under
flash a pale patch clips to the paper’s white and the region leaks.

### Functions

| [`locate_patch`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.locate_patch)(image, \*[, seed, seed_share, ...])   | The uniform patch at `seed`, and the ring of substrate just outside it.                                                       |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------|
| [`locate_patch_centre`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.locate_patch_centre)(bgr, gray)                     | A [`LOCATORS`](_autosummary/inkmap.locate.html.md#inkmap.locate.LOCATORS) strategy: the patch at the frame's centre. |

### Classes

| [`PatchRegions`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.PatchRegions)(patch, substrate, region, quad, ok)   | A located patch: masks over the frame, its geometry, and how far to trust them.   |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|

### *class* inkmap.locate.patch.PatchRegions(patch, substrate, region, quad, ok, notes=(), seed_lab=(nan, nan, nan), threshold_delta_e=nan, area_share=0.0, rectangularity=0.0, touches_border=False, hole_share=0.0, outline_deviation_px=nan, substrate_px=0, ring_px=(0.0, 0.0))

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located patch: masks over the frame, its geometry, and how far to trust them.

`patch` is the interior, eroded clear of the edge; `substrate` a ring of bare
substrate just outside; `region` the whole patch, uneroded. `quad` is the
patch’s corners, clockwise as seen on screen from the one nearest the image’s
top-left, to a fraction of a pixel when its sides could be fitted (`None` if no
region was found). `ok` is `not notes`.

The rest say why: `seed_lab` the patch colour, `threshold_delta_e` the split
used, `area_share` of the frame, `rectangularity` (region over fitted quad),
`outline_deviation_px` (95th percentile of the outline’s distance from the
fitted sides), `hole_share` (share of the interior not the patch’s colour),
`substrate_px`, and `ring_px` (the ring’s inner and outer distance).

#### *property* placement *: [Placement](_autosummary/inkmap.types.html.md#inkmap.types.Placement) | [None](https://docs.python.org/3/builtins/constants.html#None)*

The patch and its substrate ring as a placement, or `None` without a quad.

The model is the patch as foreground inside a border of background as wide as
the substrate ring’s outer edge, in units of about one pixel. So
`inkmap.analyze()` and [`inkmap.measure()`](_autosummary/inkmap.html.md#inkmap.measure) treat the patch as any other
mark, and `measure` compares the patch with the substrate round it. The
placement’s `quad` is that bordered model’s, not the patch’s: the patch’s own
corners are `quad`. `measure` averages the whole border, background
and all, where `substrate` keeps only its paper-like pixels: on a thin
paper border, measure with `substrate` instead.

### inkmap.locate.patch.locate_patch(image, `*`, seed='centre', seed_share=0.04, min_delta_e=4.0, max_delta_e=25.0, edge_margin_share=0.08, ring_share=(0.02, 0.06), min_area_share=0.01, min_rectangularity=0.85, min_substrate_px=50, min_substrate_lift=1.0, max_substrate_chroma=15.0, min_side_share=0.15, min_edge_step=3.0)

The uniform patch at `seed`, and the ring of substrate just outside it.

`image` is a path, a BGR (or BGRA) array, or a grey array, 8-bit. `seed` is
`"centre"` or an `(x, y)` pixel inside the patch; its colour is the median of a
window `seed_share` of the frame’s shorter side across. Pixels within the Otsu
split of the CIELAB distance to it, clamped to `[min_delta_e, max_delta_e]`, are
candidates, and the connected candidate region at the seed is the patch.

`edge_margin_share` erodes the interior, and `ring_share` places the
substrate ring, both as shares of the patch’s shorter side. The verdict fails, with
a note saying why, when the patch is under `min_area_share` of the frame, less
rectangular than `min_rectangularity` (area over its minimum-area rectangle’s:
where a pale patch leaked into the paper), cut by the frame’s edge, or when the
ring holds under `min_substrate_px` pixels of substrate, substrate no lighter than
the patch by `min_substrate_lift` L\*, or substrate on fewer than three sides
(`min_side_share` of that side’s ring each), or when a side of the patch has no
colour step of `min_edge_step` across it – the sign of a region that leaked into
shaded paper. A failed verdict on a leaked region is retried at a tighter
threshold.

* **Return type:**
  [`PatchRegions`](_autosummary/inkmap.locate.patch.html.md#inkmap.locate.patch.PatchRegions)

### inkmap.locate.patch.locate_patch_centre(bgr, gray)

A [`LOCATORS`](_autosummary/inkmap.locate.html.md#inkmap.locate.LOCATORS) strategy: the patch at the frame’s centre.

Registered as `"patch"` but not in the default cascade, so
`inkmap.find(photo, locators=["patch"])` opts in. Returns nothing unless the
verdict is `ok`.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]


# _autosummary/inkmap.locate.qr.html.md

# inkmap.locate.qr

Locating QR symbols: a cascade of interchangeable strategies.

Measured on 189 real photographs from Wikimedia Commons (varied angle, lighting,
substrate, print quality):

| locator            | images detected   |
|--------------------|-------------------|
| zxing-cpp          | 74%               |
| OpenCV Aruco-based | 68%               |
| OpenCV classic     | 43%               |
| **union**          | **80%**           |

So OpenCV alone forfeits about 37 points of recall. All three are permissively licensed
(Apache-2.0) and ship as wheels. Deliberately *not* used: `qrdet`/`qreader`, whose
MIT metadata is misleading – they depend on `ultralytics`, which is AGPL-3.0.

## Getting the module matrix

Decoding gives the payload, but the payload does **not** determine the module pattern:
error-correction level and mask pattern are encoder choices not recoverable from the
text, so re-encoding the payload can yield a differently-sized, differently-masked
matrix. It is a silent-wrong-answer path and is not used here. The pattern is read from
the image instead: OpenCV’s `straight_qrcode` is a bit-exact sample, and where that
is unavailable the grid is sampled directly.

### Functions

| [`locate_qr_opencv`](_autosummary/inkmap.locate.qr.html.md#inkmap.locate.qr.locate_qr_opencv)(bgr, gray)                     | OpenCV's classic `QRCodeDetector`.                                                 |
|--------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`locate_qr_aruco`](_autosummary/inkmap.locate.qr.html.md#inkmap.locate.qr.locate_qr_aruco)(bgr, gray)                      | OpenCV's `QRCodeDetectorAruco` -- finds the finder patterns as Aruco-like markers. |
| [`locate_qr_zxing`](_autosummary/inkmap.locate.qr.html.md#inkmap.locate.qr.locate_qr_zxing)(bgr, gray)                      | zxing-cpp.                                                                         |
| [`sample_matrix`](_autosummary/inkmap.locate.qr.html.md#inkmap.locate.qr.sample_matrix)(gray, transform, n, \*[, window]) | Read the module matrix off the image at the grid intersections.                    |

### inkmap.locate.qr.locate_qr_aruco(bgr, gray)

OpenCV’s `QRCodeDetectorAruco` – finds the finder patterns as Aruco-like
markers. Notably more robust than the classic detector on real photographs.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.qr.locate_qr_opencv(bgr, gray)

OpenCV’s classic `QRCodeDetector`. Corners are inclusive pixel indices.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.qr.locate_qr_zxing(bgr, gray)

zxing-cpp. Highest recall of the three, and its corners are the continuous outer
boundary (spanning exactly `N * scale`), not inclusive pixel indices.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)]

### inkmap.locate.qr.sample_matrix(gray, transform, n, `*`, window=3)

Read the module matrix off the image at the grid intersections.

ISO/IEC 18004’s reference decode algorithm samples a small area centred on each
grid intersection and thresholds. Used when no decoder handed us a matrix – notably
when the print is too faint to decode, which is exactly the case that must still
work.

* **Return type:**
  `ndarray`


# _autosummary/inkmap.models.html.md

# inkmap.models

Shape models: what the foreground is expected to look like.

A model is anything that can answer [`occupancy()`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.Model.occupancy) – is
this point in the mark’s own coordinate system foreground? – plus report its
[`extent`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.Model.extent). That is the whole contract, and it is what
lets one pipeline serve QR symbols, barcodes, printed letters and arbitrary artwork.

> from inkmap import models

> models.MatrixModel(cells)          # QR, Data Matrix, Aztec: a grid of cells
> models.BarsModel(bars)             # EAN, Code 128, …: a run of bars
> models.RasterModel(mask)           # a logo, a scan, anything you can draw
> models.PolygonModel(outlines)      # exact vector outlines, holes included
> models.GlyphModel(“ABC”)           # printed text, rendered via Pillow

Anything duck-typed to the same two members works just as well – there is no base
class to inherit and no registration step.

### Functions

| [`render_model`](_autosummary/inkmap.models.html.md#inkmap.models.render_model)(model[, scale, supersample])   | Rasterise any model to a float `[0, 1]` array at `scale` px per model unit.              |
|----------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------|
| [`text_model`](_autosummary/inkmap.models.html.md#inkmap.models.text_model)(text, \*\*kwargs)                | Convenience constructor for [`GlyphModel`](_autosummary/inkmap.models.html.md#inkmap.models.GlyphModel). |

### Classes

| [`Model`](_autosummary/inkmap.models.html.md#inkmap.models.Model)(\*args, \*\*kwargs)                      | The shape of a mark, in its own coordinate system.                                |
|-------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`BaseModel`](_autosummary/inkmap.models.html.md#inkmap.models.BaseModel)()                                    | Mixin supplying `render()` and a `feature_size` estimate.                         |
| [`MatrixModel`](_autosummary/inkmap.models.html.md#inkmap.models.MatrixModel)(cells[, metadata])                 | A 2-D grid of foreground/background cells -- a QR symbol's module matrix.         |
| [`BarsModel`](_autosummary/inkmap.models.html.md#inkmap.models.BarsModel)(bars[, height, metadata])            | A 1-D run of foreground/background bars, extruded vertically -- a linear barcode. |
| [`RasterModel`](_autosummary/inkmap.models.html.md#inkmap.models.RasterModel)(mask[, metadata])                  | Foreground given as an image: a logo, a scan, a pre-rendered glyph.               |
| [`PolygonModel`](_autosummary/inkmap.models.html.md#inkmap.models.PolygonModel)(polygons[, extent_override, ...]) | Foreground as closed outlines, with holes -- the exact case.                      |
| [`GlyphModel`](_autosummary/inkmap.models.html.md#inkmap.models.GlyphModel)(text[, font_path, font_size, ...])  | A run of printed text, rendered once at high resolution.                          |

### *class* inkmap.models.BarsModel(bars, height=20.0, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A 1-D run of foreground/background bars, extruded vertically – a linear barcode.

`bars` is a boolean array over the narrowest module width, `True` for a bar.
Model space is `(len(bars), height)`; `height` is in the same module units, so
a 95-module EAN-13 printed twice as tall as it is wide would use `height=190`.
Height rarely matters for coverage (the pattern is constant along `v`) but it
fixes the aspect ratio for rendering and refinement.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

One module – the narrowest bar, which is what must be resolved.

### *class* inkmap.models.BaseModel

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Mixin supplying [`render()`](_autosummary/inkmap.models.html.md#inkmap.models.BaseModel.render) and a [`feature_size`](_autosummary/inkmap.models.html.md#inkmap.models.BaseModel.feature_size) estimate.

Anything with `extent` and `occupancy` gets both for free.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Estimated smallest-feature size, in model units, from the rendered shape.

Taken as twice the median distance-to-edge over foreground – i.e. the typical
stroke width. The median rather than the minimum, because every shape has a few
pixels at a corner or a serif whose distance-to-edge is near zero, and letting
those set the scale would declare every image unmeasurable.

Cached: it costs a render, and the answer cannot change for an immutable model.

#### render(scale=8.0, `*`, supersample=4)

Rasterise the model at `scale` pixels per model unit.

Returns a float array in `[0, 1]` where 1 is foreground. Anti-aliased by
supersampling, because the main consumer is template alignment against a
photograph, and a hard-edged template correlates poorly with soft real edges.

* **Return type:**
  `ndarray`

### *class* inkmap.models.GlyphModel(text, font_path=None, font_size=256, padding=8, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A run of printed text, rendered once at high resolution.

Text is a raster problem in practice: fonts are outlines, but hinting, kerning and
anti-aliasing mean the printed shape is what the renderer produced, not the ideal
outline. So this renders through PIL at a resolution well above the photograph’s
and treats the result as a [`RasterModel`](_autosummary/inkmap.models.html.md#inkmap.models.RasterModel).

Requires Pillow, and a font file for anything but the (very coarse) PIL default –
pass `font_path`. Model space is the rendered pixel grid.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Typical stroke width of the rendered text, in raster cells.

### *class* inkmap.models.MatrixModel(cells, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A 2-D grid of foreground/background cells – a QR symbol’s module matrix.

`cells[row, col]` is `True` where the cell is foreground. Model space is
`(n_cols, n_rows)` in cells, origin at the mark’s own top-left, so cell
`(i, j)` occupies `u in [j, j+1)`, `v in [i, i+1)`.

Also serves Data Matrix, Aztec, and any other matrix symbology: only the cell
grid matters here, not how it was decoded.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

One cell – for a matrix symbology the cell *is* the smallest feature.

### *class* inkmap.models.Model(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

The shape of a mark, in its own coordinate system.

Implement this – or just duck-type it – to teach the package a new kind of mark.
Two members are required; `render()` has a working default in
[`BaseModel`](_autosummary/inkmap.models.html.md#inkmap.models.BaseModel).

#### *property* extent *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[float](https://docs.python.org/3/builtins/functions.html#float), [float](https://docs.python.org/3/builtins/functions.html#float)]*

`(width, height)` of model space, in the model’s natural units.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Size of the smallest feature that must be resolved, in model units.

A model unit is not a feature. A QR module *is* the smallest feature, so its
feature size is 1. But a glyph rendered onto a 512-cell raster has strokes tens
of cells wide, and a model unit there is far smaller than anything that must be
resolved. Whether an image can support a measurement depends on pixels per
*feature*, not pixels per unit, so this is what makes that judgement portable
across model kinds.

[`BaseModel`](_autosummary/inkmap.models.html.md#inkmap.models.BaseModel) estimates it from the rendered shape; grid models override
it with the exact value.

#### occupancy(u, v)

Foreground indicator at model coordinates `(u, v)`.

`u` and `v` are float arrays of any matching shape. Returns an array of the
same shape, boolean or float in `[0, 1]`. Points outside [`extent`](_autosummary/inkmap.models.html.md#inkmap.models.Model.extent) must
return 0 – callers rely on that to bound the mark.

Must be vectorised: it is called with millions of points.

* **Return type:**
  `ndarray`

### *class* inkmap.models.PolygonModel(polygons, extent_override=None, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

Foreground as closed outlines, with holes – the exact case.

`polygons` is a sequence of `(N, 2)` float arrays of `(u, v)` vertices. Use
the even-odd rule: a polygon inside another cuts a hole, which is what letters like
‘o’ and ‘B’ need. No resolution is involved, so coverage error is limited only by
the supersampling rate.

#### occupancy(u, v)

Even-odd crossing test, vectorised over all points and all edges.

* **Return type:**
  `ndarray`

### *class* inkmap.models.RasterModel(mask, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

Foreground given as an image: a logo, a scan, a pre-rendered glyph.

`mask` may be boolean or float in `[0, 1]`; float is respected, so an
anti-aliased source keeps its soft edges. Model space is `(width, height)` in
raster cells.

### inkmap.models.render_model(model, scale=8.0, `*`, supersample=4)

Rasterise any model to a float `[0, 1]` array at `scale` px per model unit.

* **Return type:**
  `ndarray`

### inkmap.models.text_model(text, \*\*kwargs)

Convenience constructor for [`GlyphModel`](_autosummary/inkmap.models.html.md#inkmap.models.GlyphModel).

* **Return type:**
  [`GlyphModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.GlyphModel)

### Modules

| [`base`](_autosummary/inkmap.models.base.html.md#module-inkmap.models.base)         | What a *model* is, and how it becomes pixels.                                  |
|-----------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`freeform`](_autosummary/inkmap.models.freeform.html.md#module-inkmap.models.freeform) | Models for shapes that are not on a grid: rasters, polygons, and text.         |
| [`grid`](_autosummary/inkmap.models.grid.html.md#module-inkmap.models.grid)         | Models whose foreground is defined on a regular grid: QR symbols and barcodes. |


# _autosummary/inkmap.models.base.html.md

# inkmap.models.base

What a *model* is, and how it becomes pixels.

A model answers one question: **given a point in the mark’s own coordinate system, is
that point foreground?** Everything else in this package – locating, refining,
rasterising, measuring – is written against that one question, which is why the same
machinery serves QR symbols, barcodes, printed letters and any shape a user supplies.

## Model space

Each model defines its own natural units and its own extent. A QR symbol is `N x N`
modules; a Code 128 barcode is `n x 1` modules wide by one unit tall; a glyph is
whatever its em-box says. Nothing outside this module needs to know which – the
[`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement) carries a homography from model space to image pixels,
and that is the only bridge required.

## Why `occupancy` and not “give me a bitmap”

Coverage is computed by supersampling each image pixel’s footprint back into model
space. If a model can answer occupancy *analytically* – and a QR module grid or a
barcode can – the result is exact, limited only by the supersampling rate. Forcing
every model through a bitmap would quantise it twice: once rendering, once sampling.
Models that genuinely are rasters (a scanned logo, a rendered glyph) implement
occupancy as a lookup and lose nothing.

### Functions

| [`render_model`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.render_model)(model[, scale, supersample])   | Rasterise any model to a float `[0, 1]` array at `scale` px per model unit.   |
|----------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|

### Classes

| [`Model`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.Model)(\*args, \*\*kwargs)   | The shape of a mark, in its own coordinate system.        |
|------------------------------------------------------------------------------|-----------------------------------------------------------|
| [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)()                 | Mixin supplying `render()` and a `feature_size` estimate. |

### *class* inkmap.models.base.BaseModel

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Mixin supplying [`render()`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel.render) and a [`feature_size`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel.feature_size) estimate.

Anything with `extent` and `occupancy` gets both for free.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Estimated smallest-feature size, in model units, from the rendered shape.

Taken as twice the median distance-to-edge over foreground – i.e. the typical
stroke width. The median rather than the minimum, because every shape has a few
pixels at a corner or a serif whose distance-to-edge is near zero, and letting
those set the scale would declare every image unmeasurable.

Cached: it costs a render, and the answer cannot change for an immutable model.

#### render(scale=8.0, `*`, supersample=4)

Rasterise the model at `scale` pixels per model unit.

Returns a float array in `[0, 1]` where 1 is foreground. Anti-aliased by
supersampling, because the main consumer is template alignment against a
photograph, and a hard-edged template correlates poorly with soft real edges.

* **Return type:**
  `ndarray`

### *class* inkmap.models.base.Model(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

The shape of a mark, in its own coordinate system.

Implement this – or just duck-type it – to teach the package a new kind of mark.
Two members are required; `render()` has a working default in
[`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel).

#### *property* extent *: [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[float](https://docs.python.org/3/builtins/functions.html#float), [float](https://docs.python.org/3/builtins/functions.html#float)]*

`(width, height)` of model space, in the model’s natural units.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Size of the smallest feature that must be resolved, in model units.

A model unit is not a feature. A QR module *is* the smallest feature, so its
feature size is 1. But a glyph rendered onto a 512-cell raster has strokes tens
of cells wide, and a model unit there is far smaller than anything that must be
resolved. Whether an image can support a measurement depends on pixels per
*feature*, not pixels per unit, so this is what makes that judgement portable
across model kinds.

[`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel) estimates it from the rendered shape; grid models override
it with the exact value.

#### occupancy(u, v)

Foreground indicator at model coordinates `(u, v)`.

`u` and `v` are float arrays of any matching shape. Returns an array of the
same shape, boolean or float in `[0, 1]`. Points outside [`extent`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.Model.extent) must
return 0 – callers rely on that to bound the mark.

Must be vectorised: it is called with millions of points.

* **Return type:**
  `ndarray`

### inkmap.models.base.render_model(model, scale=8.0, `*`, supersample=4)

Rasterise any model to a float `[0, 1]` array at `scale` px per model unit.

* **Return type:**
  `ndarray`


# _autosummary/inkmap.models.freeform.html.md

# inkmap.models.freeform

Models for shapes that are not on a grid: rasters, polygons, and text.

These are the escape hatches. Anything you can draw, scan, or describe as outlines
becomes a model here, and the rest of the package treats it exactly like a QR symbol.

[`PolygonModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.PolygonModel) is the only *exact* one – a point-in-polygon test has no
resolution. [`RasterModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.RasterModel) quantises to its own grid, so give it enough
resolution: its cells should be several times smaller than an image pixel maps to,
or the raster’s own edges become the accuracy limit rather than the photograph’s.

### Functions

| [`text_model`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.text_model)(text, \*\*kwargs)   | Convenience constructor for [`GlyphModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.GlyphModel).   |
|---------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------|

### Classes

| [`RasterModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.RasterModel)(mask[, metadata])                  | Foreground given as an image: a logo, a scan, a pre-rendered glyph.   |
|-------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`PolygonModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.PolygonModel)(polygons[, extent_override, ...]) | Foreground as closed outlines, with holes -- the exact case.          |
| [`GlyphModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.GlyphModel)(text[, font_path, font_size, ...])  | A run of printed text, rendered once at high resolution.              |

### *class* inkmap.models.freeform.GlyphModel(text, font_path=None, font_size=256, padding=8, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A run of printed text, rendered once at high resolution.

Text is a raster problem in practice: fonts are outlines, but hinting, kerning and
anti-aliasing mean the printed shape is what the renderer produced, not the ideal
outline. So this renders through PIL at a resolution well above the photograph’s
and treats the result as a [`RasterModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.RasterModel).

Requires Pillow, and a font file for anything but the (very coarse) PIL default –
pass `font_path`. Model space is the rendered pixel grid.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Typical stroke width of the rendered text, in raster cells.

### *class* inkmap.models.freeform.PolygonModel(polygons, extent_override=None, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

Foreground as closed outlines, with holes – the exact case.

`polygons` is a sequence of `(N, 2)` float arrays of `(u, v)` vertices. Use
the even-odd rule: a polygon inside another cuts a hole, which is what letters like
‘o’ and ‘B’ need. No resolution is involved, so coverage error is limited only by
the supersampling rate.

#### occupancy(u, v)

Even-odd crossing test, vectorised over all points and all edges.

* **Return type:**
  `ndarray`

### *class* inkmap.models.freeform.RasterModel(mask, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

Foreground given as an image: a logo, a scan, a pre-rendered glyph.

`mask` may be boolean or float in `[0, 1]`; float is respected, so an
anti-aliased source keeps its soft edges. Model space is `(width, height)` in
raster cells.

### inkmap.models.freeform.text_model(text, \*\*kwargs)

Convenience constructor for [`GlyphModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.GlyphModel).

* **Return type:**
  [`GlyphModel`](_autosummary/inkmap.models.freeform.html.md#inkmap.models.freeform.GlyphModel)


# _autosummary/inkmap.models.grid.html.md

# inkmap.models.grid

Models whose foreground is defined on a regular grid: QR symbols and barcodes.

Both answer occupancy by indexing, so their coverage is exact up to the supersampling
rate – there is no intermediate bitmap to quantise them twice.

### Classes

| [`MatrixModel`](_autosummary/inkmap.models.grid.html.md#inkmap.models.grid.MatrixModel)(cells[, metadata])      | A 2-D grid of foreground/background cells -- a QR symbol's module matrix.         |
|--------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`BarsModel`](_autosummary/inkmap.models.grid.html.md#inkmap.models.grid.BarsModel)(bars[, height, metadata]) | A 1-D run of foreground/background bars, extruded vertically -- a linear barcode. |

### *class* inkmap.models.grid.BarsModel(bars, height=20.0, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A 1-D run of foreground/background bars, extruded vertically – a linear barcode.

`bars` is a boolean array over the narrowest module width, `True` for a bar.
Model space is `(len(bars), height)`; `height` is in the same module units, so
a 95-module EAN-13 printed twice as tall as it is wide would use `height=190`.
Height rarely matters for coverage (the pattern is constant along `v`) but it
fixes the aspect ratio for rendering and refinement.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

One module – the narrowest bar, which is what must be resolved.

### *class* inkmap.models.grid.MatrixModel(cells, metadata=dict())

Bases: [`BaseModel`](_autosummary/inkmap.models.base.html.md#inkmap.models.base.BaseModel)

A 2-D grid of foreground/background cells – a QR symbol’s module matrix.

`cells[row, col]` is `True` where the cell is foreground. Model space is
`(n_cols, n_rows)` in cells, origin at the mark’s own top-left, so cell
`(i, j)` occupies `u in [j, j+1)`, `v in [i, i+1)`.

Also serves Data Matrix, Aztec, and any other matrix symbology: only the cell
grid matters here, not how it was decoded.

#### *property* feature_size *: [float](https://docs.python.org/3/builtins/functions.html#float)*

One cell – for a matrix symbology the cell *is* the smallest feature.


# _autosummary/inkmap.geometry.html.md

# inkmap.geometry

Model space <-> image space: transforms, and refining them against the photograph.

The central object is a homography mapping *model coordinates* to image pixels. Get it
right and every mask, sample and margin polygon follows exactly. Get it wrong by a
pixel and every downstream number inherits the error, while the mask still looks
plausible.

Three half-pixel conventions have to agree, and each is invisible on inspection:

1. **Pixel centre vs pixel corner.** OpenCV treats integer coordinate `x` as the
   *centre* of a pixel spanning `[x-0.5, x+0.5)`. Rasterising `[x, x+1)` instead –
   the natural array-indexing reading – offsets the entire coverage map by half a
   pixel.
2. **The template raster.** A model rendered at `s` px per unit puts template pixel
   `t` over `[t/s, (t+1)/s)` in model units, so its *centre* is `(t+0.5)/s`.
   Omitting that half-pixel puts a fixed ~0.7 px bias into every refinement.
3. **Detector corner conventions differ.** OpenCV’s QR corners are the integer index of
   the last *contained* pixel; zxing-cpp returns the continuous outer boundary. Measured
   directly, not read from docs – hence `inclusive_pixel_corners`.

A symptom worth recognising: if refinement error grows with the mark’s rotation angle
in the pattern `R(d) - d`, the residual `d` is a coordinate-convention offset, not
noise.

### Functions

| [`model_quad`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.model_quad)(model)                            | The model's four extent corners in model coordinates, top-left first.     |
|-----------------------------------------------------------------------------------------------|---------------------------------------------------------------------------|
| [`quad_to_transform`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.quad_to_transform)(quad, model, \*[, ...])    | Homography mapping model coordinates onto an image quad.                  |
| [`transform_to_quad`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.transform_to_quad)(transform, model)          | Image-space corners implied by a transform, in model order.               |
| [`pixels_per_unit`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.pixels_per_unit)(transform, model)            | Mean image pixels per model unit implied by a transform.                  |
| [`refine_transform`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.refine_transform)(gray, model, transform, \*) | Refine a model->image transform by ECC-aligning the rendered model.       |
| [`margin_quad`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.margin_quad)(transform, model, \*[, units])   | Image-space quad of the model plus a clear margin of `units` model units. |
| [`cell_centers`](_autosummary/inkmap.geometry.html.md#inkmap.geometry.cell_centers)(transform, n_cols, n_rows)      | `(n_rows, n_cols, 2)` image coordinates of unit-cell centres.             |

### inkmap.geometry.cell_centers(transform, n_cols, n_rows)

`(n_rows, n_cols, 2)` image coordinates of unit-cell centres.

Meaningful for grid models. ISO/IEC 18004’s reference decode algorithm samples a
small area at each grid intersection – deliberately avoiding edges rather than
modelling them – and this is where to do the same.

* **Return type:**
  `ndarray`

### inkmap.geometry.margin_quad(transform, model, `*`, units=4.0)

Image-space quad of the model plus a clear margin of `units` model units.

ISO/IEC 18004 mandates a 4-module quiet zone for QR; linear symbologies specify
light margins; printed text has its own whitespace. The margin is guaranteed
background, which makes it a reference region that – unlike background *inside*
the mark – carries no risk of spread from adjacent foreground.

* **Return type:**
  `ndarray`

### inkmap.geometry.model_quad(model)

The model’s four extent corners in model coordinates, top-left first.

* **Return type:**
  `ndarray`

### inkmap.geometry.pixels_per_unit(transform, model)

Mean image pixels per model unit implied by a transform.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.geometry.quad_to_transform(quad, model, `*`, inclusive_pixel_corners=False)

Homography mapping model coordinates onto an image quad.

`quad` must be in the *model’s* own corner order (its top-left first), which is
what the locators natively produce – do not re-sort it.

Set `inclusive_pixel_corners=True` for detectors whose corners are the integer
index of the last contained pixel rather than the continuous outer edge. The quad
is then expanded half a pixel outward, removing a systematic one-pixel scale error
– which is a third of a unit at 3 px per unit.

* **Return type:**
  `ndarray`

### inkmap.geometry.refine_transform(gray, model, transform, `*`, iterations=200, eps=1e-07, blur_frac=0.25, min_correlation=0.5, margin_units=2.0)

Refine a model->image transform by ECC-aligning the rendered model.

Four detector corners are four observations; the model’s whole shape is thousands.
Aligning the rendered pattern therefore pins the 8-DoF homography far more tightly
– measured at 0.02-0.03 px corner RMS versus ~1 px from detector corners.

Returns `(transform, correlation)`, falling back to the input unchanged when the
optimiser fails or the correlation lands below `min_correlation` – a refinement
that did not converge is worse than none.

Two details do most of the work. The template is rendered at the *observed* scale;
rendering at a fixed small scale aliases the comparison and makes the result
measurably worse than no refinement at all. And the template carries a clear margin,
because blurring a template that stops at the mark’s edge makes the kernel reflect
interior content back across the border, inventing an edge profile the photograph
does not have – ECC then shifts the whole fit to match the artefact.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[`ndarray`, [`float`](https://docs.python.org/3/builtins/functions.html#float)]

### inkmap.geometry.transform_to_quad(transform, model)

Image-space corners implied by a transform, in model order.

* **Return type:**
  `ndarray`


# _autosummary/inkmap.photometry.html.md

# inkmap.photometry

Turning masks into measurements that are actually valid.

Everything here exists because a per-pixel mask is necessary but nowhere near
sufficient for measuring anything *about* the mark – its reflectance, its density, its
colour, how much of it actually printed. The failure modes are silent: they do not
raise, they return a plausible number wrong by tens of percent.

Measured on synthetic scenes with exact ground truth (see `docs/validation.md`), the
bias in recovering a foreground-only signal at 6 px per model unit:

| pixel selection   | blur=0   | sigma=1 px   | sigma=2 px   | sigma=3 px   |
|-------------------|----------|--------------|--------------|--------------|
| coverage > 0.5    | -3.3%    | -12.2%       | -23.3%       | -32.4%       |
| coverage == 1.0   | -0.0%    | -8.0%        | -19.9%       | -30.1%       |
| weight (2 sigma)  | +0.0%    | -0.2%        | -0.6%        | -1.5%        |

Two lessons. Geometric purity is necessary but *not* sufficient – a pixel entirely
under foreground still reads 30% low, because the point spread function drags
background signal into it, and that contamination has a different footprint from
partial area coverage. Only spatial erosion removes it, which is what the weight
channel is.

And erosion stops working once the blur is wide relative to a model unit: there are no
uncontaminated pixels left. That is the classic partial-volume result, and it is why
[`measurability()`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.measurability) exists – better to say the measurement is not possible than to
return a confidently wrong number.

### Functions

| [`srgb_to_linear`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.srgb_to_linear)(image)                              | Undo the sRGB transfer function, returning float in `[0, 1]`.                  |
|-----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`measurement_mask`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.measurement_mask)(ink_map, \*[, kind, purity, ...]) | Pixels safe to measure: geometrically pure, then eroded clear of edges.        |
| [`measurement_margin`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.measurement_margin)(blur_sigma, \*[, sigmas])       | Erosion radius in pixels for a given blur sigma.                               |
| [`measurability`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.measurability)(ink_map, \*[, min_pixels])           | Judge whether a foreground/background measurement can be trusted here.         |
| [`measure`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.measure)(image, ink_map, \*[, linearize, ...])      | Aggregate `image` over the safe foreground and background pixels of `ink_map`. |
| [`illumination_field`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.illumination_field)(image, ink_map, \*[, degree])   | Fit a smooth illumination field across the mark from its background pixels.    |

### Classes

| [`Measurability`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurability)(ok, pixels_per_feature, ...[, ...])   | Whether a trustworthy measurement is possible on this image at all.           |
|------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| [`Measurement`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurement)(foreground_mean, foreground_std, ...)   | Aggregated signal over foreground and background, with its validity attached. |

### *class* inkmap.photometry.Measurability(ok, pixels_per_feature, blur_sigma, resolution_ratio, n_foreground_pixels, n_background_pixels, reasons=())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Whether a trustworthy measurement is possible on this image at all.

#### resolution_ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

`pixels_per_feature / blur_sigma`. Below ~6 the blur is wide relative to the
mark’s smallest feature and no erosion leaves uncontaminated pixels.

### *class* inkmap.photometry.Measurement(foreground_mean, foreground_std, foreground_median, background_mean, background_std, background_median, n_foreground, n_background, measurability=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Aggregated signal over foreground and background, with its validity attached.

`measurability` is carried along deliberately: a caller that ignores it has to do
so explicitly.

#### *property* contrast *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground minus background.

#### *property* ratio *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Foreground over background; `nan` when the background reads zero.

#### *property* snr *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Contrast over the pooled standard deviation.

### inkmap.photometry.illumination_field(image, ink_map, `*`, degree=1)

Fit a smooth illumination field across the mark from its background pixels.

The background within the mark samples the illumination across the whole mark, so
the scene calibrates itself – no flat-field frame required. A first-order (planar)
fit handles the usual oblique-lighting gradient; degree 2 handles vignetting
curvature at the cost of being able to absorb real signal.

Returns a field normalised to mean 1.0 over the mark; divide by it to flatten.

* **Return type:**
  `ndarray`

### inkmap.photometry.measurability(ink_map, `*`, min_pixels=50)

Judge whether a foreground/background measurement can be trusted here.

Returning a number quietly biased by 30% is worse than refusing, so this is checked
up front and attached to every [`Measurement`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurement).

* **Return type:**
  [`Measurability`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurability)

### inkmap.photometry.measure(image, ink_map, `*`, linearize=True, flatten=False, margin=None, robust=True)

Aggregate `image` over the safe foreground and background pixels of `ink_map`.

`image` is a path or an array (a float one with `linearize=False`). It need not
be the one the mark was located in: any frame registered to it works, which is the
usual way to measure a different exposure, channel or modality using geometry
established once on the sharpest frame.

`linearize` undoes sRGB encoding first – leave it on for anything from a normal
camera pipeline, off for already-linear data. `flatten` divides out a fitted
illumination field. `robust` reports medians alongside means; on real photographs
they diverge exactly where something is wrong, which makes the pair a free
diagnostic.

* **Return type:**
  [`Measurement`](_autosummary/inkmap.photometry.html.md#inkmap.photometry.Measurement)

### inkmap.photometry.measurement_margin(blur_sigma, `*`, sigmas=2.0)

Erosion radius in pixels for a given blur sigma. At least 1 px.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### inkmap.photometry.measurement_mask(ink_map, `*`, kind='foreground', purity=0.999, margin=None)

Pixels safe to measure: geometrically pure, then eroded clear of edges.

`kind` selects `"foreground"` or `"background"`. `purity` is the coverage
threshold for “pure”; the default demands essentially total coverage, which is the
point – a partially covered pixel biases the mean toward the other class.

This is the mask to use for a measurement. `InkMap.foreground_mask()` is for
display and for anything that only needs a label.

* **Return type:**
  `ndarray`

### inkmap.photometry.srgb_to_linear(image)

Undo the sRGB transfer function, returning float in `[0, 1]`.

Averaging pixel values without this is a real error, not a nicety: sRGB values are
perceptually encoded, so the mean of encoded values is not the encoded mean
intensity. Any difference between two exposures compounds it. Apply before any
arithmetic that claims to be about light.

The piecewise IEC 61966-2-1 curve, not the 2.2 power approximation.

* **Return type:**
  `ndarray`


# _autosummary/inkmap.config.html.md

# inkmap.config

Tunable defaults, in one place.

Every number the algorithms depend on lives here rather than inline, so behaviour can
be adjusted without editing logic and the meaning of each constant is documented
exactly once. Functions take these as keyword-only defaults; nothing reads the module
at call time, so overriding one is a call-site concern, not global mutable state.

### Module Attributes

| [`SUPERSAMPLES`](_autosummary/inkmap.config.html.md#inkmap.config.SUPERSAMPLES)                   | Sub-samples per pixel per axis when computing area coverage.                                                                                                                                                                                                                                                                                                                            |
|---------------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`ECC_TEMPLATE_BLUR_FRAC`](_autosummary/inkmap.config.html.md#inkmap.config.ECC_TEMPLATE_BLUR_FRAC)         | Gaussian smoothing of the ECC template, as a fraction of one model unit's rendered size.                                                                                                                                                                                                                                                                                                |
| [`ECC_MIN_CORRELATION`](_autosummary/inkmap.config.html.md#inkmap.config.ECC_MIN_CORRELATION)            | Minimum ECC correlation for a refinement to be accepted.                                                                                                                                                                                                                                                                                                                                |
| [`ECC_MIN_SCALE`](_autosummary/inkmap.config.html.md#inkmap.config.ECC_MIN_SCALE)                  | The template is rendered at the observed pixels-per-unit, clamped here.                                                                                                                                                                                                                                                                                                                 |
| [`TEMPLATE_MARGIN_UNITS`](_autosummary/inkmap.config.html.md#inkmap.config.TEMPLATE_MARGIN_UNITS)          | Clear margin rendered around the ECC template, in model units.                                                                                                                                                                                                                                                                                                                          |
| [`MARGIN_UNITS`](_autosummary/inkmap.config.html.md#inkmap.config.MARGIN_UNITS)                   | Default clear margin around a mark, in model units, labelled Region.MARGIN.                                                                                                                                                                                                                                                                                                             |
| [`PURE_COVERAGE_TOL`](_autosummary/inkmap.config.html.md#inkmap.config.PURE_COVERAGE_TOL)              | Coverage within this of 1.0 (or 0.0) counts as pure.                                                                                                                                                                                                                                                                                                                                    |
| [`EDGE_MARGIN_SIGMAS`](_autosummary/inkmap.config.html.md#inkmap.config.EDGE_MARGIN_SIGMAS)             | Default erosion of the pure-foreground mask, in multiples of the estimated blur sigma.                                                                                                                                                                                                                                                                                                  |
| [`DEFAULT_BLUR_SIGMA`](_autosummary/inkmap.config.html.md#inkmap.config.DEFAULT_BLUR_SIGMA)             | Fallback blur sigma (px) when it cannot be estimated from the image.                                                                                                                                                                                                                                                                                                                    |
| [`MIN_SCALE_OVER_SIGMA`](_autosummary/inkmap.config.html.md#inkmap.config.MIN_SCALE_OVER_SIGMA)           | Below this ratio of pixels-per-unit to blur sigma, no erosion can recover an uncontaminated measurement -- the blur is wide relative to a unit and every pixel is mixed.                                                                                                                                                                                                                |
| [`SATURATION_LEVEL`](_autosummary/inkmap.config.html.md#inkmap.config.SATURATION_LEVEL)               | Pixels at or above this 8-bit level are treated as clipped and excluded.                                                                                                                                                                                                                                                                                                                |
| [`BLACK_CLIP_LEVEL`](_autosummary/inkmap.config.html.md#inkmap.config.BLACK_CLIP_LEVEL)               | Pixels at or below this level are treated as crushed black and excluded.                                                                                                                                                                                                                                                                                                                |
| [`DEFAULT_LOCATORS`](_autosummary/inkmap.config.html.md#inkmap.config.DEFAULT_LOCATORS)               | Locator strategies tried by default, in order.                                                                                                                                                                                                                                                                                                                                          |
| [`LOCATE_RETRY_PADDING`](_autosummary/inkmap.config.html.md#inkmap.config.LOCATE_RETRY_PADDING)           | a coarse placement that was not decoded, or is under `MIN_COARSE_PIXELS_PER_FEATURE`, is retried on a full-resolution crop around it, padded on each side by this fraction of the placement's larger bounding-box side.                                                                                                                                                                 |
| [`MIN_COARSE_PIXELS_PER_FEATURE`](_autosummary/inkmap.config.html.md#inkmap.config.MIN_COARSE_PIXELS_PER_FEATURE)  | below this many image pixels per model feature (a QR module, a barcode's narrowest bar) *in the downscaled frame*, the model a locator reads off that frame is unreliable even when the code decodes -- with modules at 2 px a 25 x 25 QR is read as 21 x 21, at 2.5-3.5 px tens of its 625 modules flip, and only from 4 px are they all right (synthetic pages, `locate(scale=0.5)`). |
| [`MARK_DARK_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_DARK_SHARE)                | A pixel is foreground when it is darker than this share of the local mean brightness.                                                                                                                                                                                                                                                                                                   |
| [`MARK_MIN_CONTRAST`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MIN_CONTRAST)              | ...and darker than the local mean by at least this many grey levels (of 255).                                                                                                                                                                                                                                                                                                           |
| [`MARK_LOCAL_WINDOW_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_LOCAL_WINDOW_SHARE)        | wider than any mark, so a mark's own ink does not raise the threshold inside it.                                                                                                                                                                                                                                                                                                        |
| [`MARK_BORDER_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_BORDER_PX)                 | A contour within this many pixels of the frame's edge is cut by it.                                                                                                                                                                                                                                                                                                                     |
| [`MARK_POLY_EPSILON_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_POLY_EPSILON_SHARE)        | A contour is a quadrilateral when a polygon within this share of its perimeter fits it with four vertices (`cv2.approxPolyDP`'s epsilon).                                                                                                                                                                                                                                               |
| [`MARK_MAX_SIDE_RATIO`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MAX_SIDE_RATIO)            | A quadrilateral whose opposite sides differ by more than this factor is not a square seen at any plausible incidence.                                                                                                                                                                                                                                                                   |
| [`MARK_MIN_HOLE_AREA_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MIN_HOLE_AREA_SHARE)       | the square is solid.                                                                                                                                                                                                                                                                                                                                                                    |
| [`MARK_CORNER_TRIM_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_CORNER_TRIM_SHARE)         | Contour points within this share of a side's length from either corner are left out of that side's line fit: the corner is where binarisation rounds the outline.                                                                                                                                                                                                                       |
| [`MARK_EDGE_PROFILE_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_EDGE_PROFILE_PX)           | Each side's line is refined against the grey image along profiles this many pixels either side of it (and no more than MARK_EDGE_PROFILE_SHARE of the side's length), long enough to bracket a blurred edge, short enough not to reach a ring's next edge.                                                                                                                              |
| [`MARK_EDGE_STEP_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_EDGE_STEP_PX)              | Spacing of the samples along each edge profile, in pixels.                                                                                                                                                                                                                                                                                                                              |
| [`MARK_EDGE_ITERATIONS`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_EDGE_ITERATIONS)           | Refinement passes per side.                                                                                                                                                                                                                                                                                                                                                             |
| [`MARK_EDGE_OUTLIER_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_EDGE_OUTLIER_PX)           | A refined edge crossing further than this from the fitted line (or three times the line's scatter, if larger) is an outlier -- a glare bite, a speck -- and is refitted without.                                                                                                                                                                                                        |
| [`MARK_MAX_SIDE_SCATTER_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MAX_SIDE_SCATTER_PX)       | A quadrilateral whose refined sides scatter about their lines by more than this (rms, in pixels), or this share of its side if larger, is not a square: a disc's outline also fits four lines, but its scatter grows with its size (0.35 px for a 10 px radius, 1 px for 20 px), where a square's stays at the noise floor.                                                             |
| [`MARK_MIN_QUAD_SIDE_PX`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MIN_QUAD_SIDE_PX)          | The smallest square considered at all, in pixels on a side.                                                                                                                                                                                                                                                                                                                             |
| [`MARK_WINDOW_OVER_MAX_SIDE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_WINDOW_OVER_MAX_SIDE)      | The local-mean window is kept at least this many times the largest mark looked for (`max_side_share`): a mark wider than the window raises its own threshold and is hollowed by its own ink.                                                                                                                                                                                            |
| [`MARK_NESTED_HOLE_AREA_RATIO`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_NESTED_HOLE_AREA_RATIO)    | A square in a hole less than this many times its own area is the inner square of a nested mark (a bullseye's hole is 4x its inner square, a QR finder's 2.8x), not a mark of its own.                                                                                                                                                                                                   |
| [`MARK_MAX_ASPECT`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_MAX_ASPECT)                | A quadrilateral whose mean opposite-side lengths differ by more than this factor is a rectangle, not a square: 1.6 is a square seen at about 51 degrees of incidence.                                                                                                                                                                                                                   |
| [`MARK_CLIP_GUARD_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_CLIP_GUARD_SHARE)          | A solid square whose neighbourhood out to this many sides runs off the frame, and holds more than MARK_CLIP_GUARD_INK_SHARE foreground, may be the inner square of a nested mark the frame cuts, and is dropped.                                                                                                                                                                        |
| [`MARK_RING_SPREAD_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.MARK_RING_SPREAD_SHARE)         | `sigma_px` calibration, fitted on synthetic sheets (rotations, perspective up to 0.15, blur 0.7-1.5 px, noise 1-4) so that the median centre error is about sigma for both kinds of mark.                                                                                                                                                                                               |
| [`PATCH_SEED_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_SEED_SHARE)               | The patch colour is the median over a window this share of the frame's shorter side across, round the seed.                                                                                                                                                                                                                                                                             |
| [`PATCH_MIN_DELTA_E`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_DELTA_E)              | The CIELAB distance (Delta E) that splits patch from not-patch is Otsu's threshold, clamped to this range: below 4 the split follows noise, above 25 a pale patch leaks into white paper.                                                                                                                                                                                               |
| [`PATCH_EDGE_MARGIN_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_EDGE_MARGIN_SHARE)        | The interior is eroded clear of the patch's blurred edge by this share of its shorter side.                                                                                                                                                                                                                                                                                             |
| [`PATCH_RING_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_RING_SHARE)               | The substrate ring runs between these shares of the patch's shorter side outside it.                                                                                                                                                                                                                                                                                                    |
| [`PATCH_MIN_AREA_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_AREA_SHARE)           | Verdict thresholds.                                                                                                                                                                                                                                                                                                                                                                     |
| [`PATCH_MIN_RECTANGULARITY`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_RECTANGULARITY)       | a pale patch that leaked into the paper is no longer rectangular.                                                                                                                                                                                                                                                                                                                       |
| [`PATCH_MIN_SUBSTRATE_PX`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_SUBSTRATE_PX)         | The ring must hold at least this many substrate pixels...                                                                                                                                                                                                                                                                                                                               |
| [`PATCH_MIN_SUBSTRATE_LIFT`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_SUBSTRATE_LIFT)       | ...whose median L\* exceeds the patch's by at least this much (paper is lighter)...                                                                                                                                                                                                                                                                                                     |
| [`PATCH_MAX_SUBSTRATE_CHROMA`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MAX_SUBSTRATE_CHROMA)     | paper, not a coloured table.                                                                                                                                                                                                                                                                                                                                                            |
| [`PATCH_MIN_SIDE_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_SIDE_SHARE)           | ...on at least three sides, each holding substrate in this share of its ring.                                                                                                                                                                                                                                                                                                           |
| [`PATCH_POLY_EPSILON_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_POLY_EPSILON_SHARE)       | A patch's outline is four-sided when a polygon within this share of its perimeter fits it with four vertices.                                                                                                                                                                                                                                                                           |
| [`PATCH_MAX_RESPLITS`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MAX_RESPLITS)             | How many times the patch region may be re-split by Otsu within itself, peeling off the paper a pale patch was first merged with (one is usually enough).                                                                                                                                                                                                                                |
| [`PATCH_FLATTEN_MIN_PX`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_FLATTEN_MIN_PX)           | When the search fails, the light is fitted over the substrate it found -- at least PATCH_FLATTEN_MIN_PX pixels, by a polynomial of PATCH_FLATTEN_DEGREE (planar: the usual oblique gradient) -- divided out, and the search run once more.                                                                                                                                              |
| [`PATCH_EDGE_BAND_PX`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_EDGE_BAND_PX)             | The patch's sides are fitted to its colour edge along the direction from the patch's colour to the median colour of this band outside it (in pixels from its outline).                                                                                                                                                                                                                  |
| [`PATCH_MIN_EDGE_STEP`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_EDGE_STEP)            | A patch must show a colour step of at least this (in Delta E along the patch-to- paper direction) across every side, measured between PATCH_EDGE_STEP_OFFSET_PX inside and outside it.                                                                                                                                                                                                  |
| [`PATCH_SUBSTRATE_SPLIT_GAP`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_SUBSTRATE_SPLIT_GAP)      | The substrate ring's lightness is split (paper from a darker background) only when its two Otsu classes are this many L\* apart; shading alone spreads paper less.                                                                                                                                                                                                                      |
| [`PATCH_MIN_EDGE_CONTRAST`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MIN_EDGE_CONTRAST)        | A patch side is refined against the image only where its edge steps by at least this many 8-bit levels (along the patch-to-paper colour direction).                                                                                                                                                                                                                                     |
| [`PATCH_EDGE_LEVEL_WINDOW`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_EDGE_LEVEL_WINDOW)        | A patch side's edge level is taken per profile and smoothed over this many profiles (pixels) along the side, rather than once for the whole side: uneven light moves it along a long side, which on a faint edge tilts the fitted line.                                                                                                                                                 |
| [`PATCH_MAX_OUTLINE_DEVIATION_PX`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MAX_OUTLINE_DEVIATION_PX) | The thresholded outline must lie within this many pixels of the fitted sides (95th percentile): a lobe leaked into shaded paper, or a rounded corner, strays further.                                                                                                                                                                                                                   |
| [`PATCH_MAX_HOLE_SHARE`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_MAX_HOLE_SHARE)           | Pixels of the interior that are not the patch's colour are always left out of it.                                                                                                                                                                                                                                                                                                       |
| [`PATCH_SUBSTRATE_MAX_DELTA_E`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_SUBSTRATE_MAX_DELTA_E)    | a neighbouring light-grey patch, or a white table, can pass for paper otherwise.                                                                                                                                                                                                                                                                                                        |
| [`PATCH_INTERIOR_MADS`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_INTERIOR_MADS)            | Interior pixels further from the seed colour than the patch's median distance plus this many robust deviations (1.4826 MAD) are left out, with a pixel round them: the fringe of text or glare on the patch.                                                                                                                                                                            |
| [`PATCH_TWO_COLOUR_SEPARATION`](_autosummary/inkmap.config.html.md#inkmap.config.PATCH_TWO_COLOUR_SEPARATION)    | Two colours are distinct when their Otsu split along the principal axis is at least this many pooled deviations apart.                                                                                                                                                                                                                                                                  |

### inkmap.config.BLACK_CLIP_LEVEL *= 2*

Pixels at or below this level are treated as crushed black and excluded.

### inkmap.config.DEFAULT_BLUR_SIGMA *= 1.0*

Fallback blur sigma (px) when it cannot be estimated from the image.

### inkmap.config.DEFAULT_LOCATORS *= ('qr_zxing', 'qr_aruco', 'qr_opencv', 'barcode_zxing')*

Locator strategies tried by default, in order. Measured on 189 real photographs of
QR codes: zxing 74%, aruco 68%, opencv 43%, union 80% – the cascade is worth ~37
points of recall over OpenCV alone.

### inkmap.config.ECC_MIN_CORRELATION *= 0.5*

Minimum ECC correlation for a refinement to be accepted. Below this the refined
transform is discarded and the locator’s own corners kept.

### inkmap.config.ECC_MIN_SCALE *= 2*

The template is rendered at the observed pixels-per-unit, clamped here. Matching the
observed scale matters: rendering far below it aliases the comparison and the
refinement gets *worse* than the unrefined corners.

### inkmap.config.ECC_TEMPLATE_BLUR_FRAC *= 0.25*

Gaussian smoothing of the ECC template, as a fraction of one model unit’s rendered
size. Photographed edges are soft; a perfectly sharp template correlates poorly.

### inkmap.config.EDGE_MARGIN_SIGMAS *= 2.0*

Default erosion of the pure-foreground mask, in multiples of the estimated blur
sigma. The point spread function spreads signal across boundaries, so geometric
purity is necessary but not sufficient. ~2 sigma holds bias below 0.5%, ~3 below 0.1%.

### inkmap.config.LOCATE_RETRY_PADDING *= 0.5*

a coarse placement that was
not decoded, or is under `MIN_COARSE_PIXELS_PER_FEATURE`, is retried on a full-resolution crop around it, padded on each
side by this fraction of the placement’s larger bounding-box side. 0.5 comfortably
holds a QR quiet zone (4 modules of a symbol at least 21 wide) plus the coarse
pass’s position error, while keeping the crop a small fraction of the frame.

* **Type:**
  Coarse-to-fine locating (`locate(..., scale=s)`)

### inkmap.config.MARGIN_UNITS *= 4.0*

Default clear margin around a mark, in model units, labelled Region.MARGIN.
4 matches the QR quiet zone required by ISO/IEC 18004.

### inkmap.config.MARK_BORDER_PX *= 2*

A contour within this many pixels of the frame’s edge is cut by it. Its shape is not
the mark’s, and a clipped mark’s centre is wrong by a share of its side, so it is
dropped rather than measured.

### inkmap.config.MARK_CLIP_GUARD_SHARE *= 1.2*

A solid square whose neighbourhood out to this many sides runs off the frame, and
holds more than MARK_CLIP_GUARD_INK_SHARE foreground, may be the inner square of a
nested mark the frame cuts, and is dropped. A bullseye’s outer edge is 1.06 inner
sides out from its inner square, a QR finder’s 0.67.

### inkmap.config.MARK_CORNER_TRIM_SHARE *= 0.15*

Contour points within this share of a side’s length from either corner are left out
of that side’s line fit: the corner is where binarisation rounds the outline.

### inkmap.config.MARK_DARK_SHARE *= 0.72*

A pixel is foreground when it is darker than this share of the local mean
brightness. Relative rather than absolute, so that an unevenly lit sheet (3.5:1 from
one side to the other) and a dim frame are binarised alike.

### inkmap.config.MARK_EDGE_ITERATIONS *= 2*

Refinement passes per side. The first takes the line from the contour’s quantised
position to the edge; the second re-centres the profiles on it.

### inkmap.config.MARK_EDGE_OUTLIER_PX *= 0.75*

A refined edge crossing further than this from the fitted line (or three times the
line’s scatter, if larger) is an outlier – a glare bite, a speck – and is refitted
without.

### inkmap.config.MARK_EDGE_PROFILE_PX *= 2.5*

Each side’s line is refined against the grey image along profiles this many pixels
either side of it (and no more than MARK_EDGE_PROFILE_SHARE of the side’s length),
long enough to bracket a blurred edge, short enough not to reach a ring’s next edge.

### inkmap.config.MARK_EDGE_STEP_PX *= 0.25*

Spacing of the samples along each edge profile, in pixels.

### inkmap.config.MARK_LOCAL_WINDOW_SHARE *= 0.12*

wider
than any mark, so a mark’s own ink does not raise the threshold inside it.

* **Type:**
  The local mean is taken over a window this share of the frame’s shorter side

### inkmap.config.MARK_MAX_ASPECT *= 1.6*

A quadrilateral whose mean opposite-side lengths differ by more than this factor is
a rectangle, not a square: 1.6 is a square seen at about 51 degrees of incidence.

### inkmap.config.MARK_MAX_SIDE_RATIO *= 2.5*

A quadrilateral whose opposite sides differ by more than this factor is not a square
seen at any plausible incidence.

### inkmap.config.MARK_MAX_SIDE_SCATTER_PX *= 0.25*

A quadrilateral whose refined sides scatter about their lines by more than this
(rms, in pixels), or this share of its side if larger, is not a square: a disc’s
outline also fits four lines, but its scatter grows with its size (0.35 px for a
10 px radius, 1 px for 20 px), where a square’s stays at the noise floor. A disc
under ~10 px radius cannot be told from a square this way.

### inkmap.config.MARK_MIN_CONTRAST *= 6.0*

…and darker than the local mean by at least this many grey levels (of 255).
Without a floor, sensor noise on a near-black table is “darker than 72% of the local
mean” everywhere, and the contour search drowns in blobs.

### inkmap.config.MARK_MIN_HOLE_AREA_SHARE *= 0.02*

the square is solid.

* **Type:**
  A hole smaller than this share of its square’s area is noise

### inkmap.config.MARK_MIN_QUAD_SIDE_PX *= 5.0*

The smallest square considered at all, in pixels on a side. Lower than any mark’s
own `min_side_px`, because a nested mark’s inner square is a third of its side and
must be found for the mark to be.

### inkmap.config.MARK_NESTED_HOLE_AREA_RATIO *= 9.0*

A square in a hole less than this many times its own area is the inner square of a
nested mark (a bullseye’s hole is 4x its inner square, a QR finder’s 2.8x), not a
mark of its own. A sheet’s outline or a form’s box holds its marks in a far larger
hole.

### inkmap.config.MARK_POLY_EPSILON_SHARE *= 0.04*

A contour is a quadrilateral when a polygon within this share of its perimeter fits
it with four vertices (`cv2.approxPolyDP`’s epsilon).

### inkmap.config.MARK_RING_SPREAD_SHARE *= 0.5*

`sigma_px` calibration, fitted on synthetic sheets (rotations, perspective up to
0.15, blur 0.7-1.5 px, noise 1-4) so that the median centre error is about sigma for
both kinds of mark. A nested mark’s term is this share of the rms distance of its
squares’ centres from their mean; a solid mark, with nothing to disagree with, gets
this floor (its side-fit scatter alone understated its error ~4x).

### inkmap.config.MARK_WINDOW_OVER_MAX_SIDE *= 1.2*

The local-mean window is kept at least this many times the largest mark looked for
(`max_side_share`): a mark wider than the window raises its own threshold and is
hollowed by its own ink.

### inkmap.config.MIN_COARSE_PIXELS_PER_FEATURE *= 4.0*

below this many image pixels per model feature (a QR
module, a barcode’s narrowest bar) *in the downscaled frame*, the model a locator
reads off that frame is unreliable even when the code decodes – with modules at
2 px a 25 x 25 QR is read as 21 x 21, at 2.5-3.5 px tens of its 625 modules flip,
and only from 4 px are they all right (synthetic pages, `locate(scale=0.5)`).
Such placements are re-located on a full-resolution crop. See `locate`.

* **Type:**
  Coarse-to-fine locating

### inkmap.config.MIN_SCALE_OVER_SIGMA *= 6.0*

Below this ratio of pixels-per-unit to blur sigma, no erosion can recover an
uncontaminated measurement – the blur is wide relative to a unit and every pixel is
mixed. Results are flagged rather than silently returned. See docs/validation.md.

### inkmap.config.PATCH_EDGE_BAND_PX *= (2.0, 6.0)*

The patch’s sides are fitted to its colour edge along the direction from the patch’s
colour to the median colour of this band outside it (in pixels from its outline).

### inkmap.config.PATCH_EDGE_LEVEL_WINDOW *= 25*

A patch side’s edge level is taken per profile and smoothed over this many profiles
(pixels) along the side, rather than once for the whole side: uneven light moves it
along a long side, which on a faint edge tilts the fitted line.

### inkmap.config.PATCH_EDGE_MARGIN_SHARE *= 0.08*

The interior is eroded clear of the patch’s blurred edge by this share of its
shorter side.

### inkmap.config.PATCH_FLATTEN_MIN_PX *= 50*

When the search fails, the light is fitted over the substrate it found – at least
PATCH_FLATTEN_MIN_PX pixels, by a polynomial of PATCH_FLATTEN_DEGREE (planar: the
usual oblique gradient) – divided out, and the search run once more.

### inkmap.config.PATCH_INTERIOR_MADS *= 4.0*

Interior pixels further from the seed colour than the patch’s median distance plus
this many robust deviations (1.4826 MAD) are left out, with a pixel round them:
the fringe of text or glare on the patch.

### inkmap.config.PATCH_MAX_HOLE_SHARE *= 0.05*

Pixels of the interior that are not the patch’s colour are always left out of it.
The verdict fails when one connected blob of them covers more than this share of
the interior (another patch, or the patch itself inside a region seeded on the
paper: 7-8% in the cases seen), or when all of them together cover more than
PATCH_MAX_OFF_COLOUR_SHARE (text, specks or glare obscuring the patch).

### inkmap.config.PATCH_MAX_OUTLINE_DEVIATION_PX *= 2.0*

The thresholded outline must lie within this many pixels of the fitted sides (95th
percentile): a lobe leaked into shaded paper, or a rounded corner, strays further.

### inkmap.config.PATCH_MAX_RESPLITS *= 3*

How many times the patch region may be re-split by Otsu within itself, peeling off
the paper a pale patch was first merged with (one is usually enough).

### inkmap.config.PATCH_MAX_SUBSTRATE_CHROMA *= 15.0*

paper, not a coloured table.

* **Type:**
  …and which are low-chroma (C\*ab under this)

### inkmap.config.PATCH_MIN_AREA_SHARE *= 0.01*

Verdict thresholds. A patch under this share of the frame is too small to trust.

### inkmap.config.PATCH_MIN_DELTA_E *= 4.0*

The CIELAB distance (Delta E) that splits patch from not-patch is Otsu’s threshold,
clamped to this range: below 4 the split follows noise, above 25 a pale patch leaks
into white paper.

### inkmap.config.PATCH_MIN_EDGE_CONTRAST *= 3.0*

A patch side is refined against the image only where its edge steps by at least
this many 8-bit levels (along the patch-to-paper colour direction).

### inkmap.config.PATCH_MIN_EDGE_STEP *= 3.0*

A patch must show a colour step of at least this (in Delta E along the patch-to-
paper direction) across every side, measured between PATCH_EDGE_STEP_OFFSET_PX
inside and outside it. A leaked region’s boundary through shaded paper has none.

### inkmap.config.PATCH_MIN_RECTANGULARITY *= 0.85*

a pale patch that leaked into the paper
is no longer rectangular. (A rectangle seen in perspective scores ~0.9-1.)

* **Type:**
  Area over the minimum-area rectangle’s

### inkmap.config.PATCH_MIN_SIDE_SHARE *= 0.15*

…on at least three sides, each holding substrate in this share of its ring.

### inkmap.config.PATCH_MIN_SUBSTRATE_LIFT *= 1.0*

…whose median L\* exceeds the patch’s by at least this much (paper is lighter)…

### inkmap.config.PATCH_MIN_SUBSTRATE_PX *= 50*

The ring must hold at least this many substrate pixels…

### inkmap.config.PATCH_POLY_EPSILON_SHARE *= 0.02*

A patch’s outline is four-sided when a polygon within this share of its perimeter
fits it with four vertices.

### inkmap.config.PATCH_RING_SHARE *= (0.02, 0.06)*

The substrate ring runs between these shares of the patch’s shorter side outside
it. Narrow on purpose: a thin paper border is easily overshot onto the background.

### inkmap.config.PATCH_SEED_SHARE *= 0.04*

The patch colour is the median over a window this share of the frame’s shorter side
across, round the seed. Small, so that a seed near the patch’s edge still takes the
patch’s colour, not the paper’s.

### inkmap.config.PATCH_SUBSTRATE_MAX_DELTA_E *= 8.0*

a
neighbouring light-grey patch, or a white table, can pass for paper otherwise.

* **Type:**
  Substrate pixels must be within this Delta E of the ring’s median paper colour

### inkmap.config.PATCH_SUBSTRATE_SPLIT_GAP *= 15.0*

The substrate ring’s lightness is split (paper from a darker background) only when
its two Otsu classes are this many L\* apart; shading alone spreads paper less.

### inkmap.config.PATCH_TWO_COLOUR_SEPARATION *= 5.0*

Two colours are distinct when their Otsu split along the principal axis is at least
this many pooled deviations apart. One evenly spread population – a patch under a
lighting gradient – scores about 3.5; a patch beside its paper, far more.

### inkmap.config.PURE_COVERAGE_TOL *= 0.001*

Coverage within this of 1.0 (or 0.0) counts as pure. Not exactly 1.0, to tolerate
float rounding in the raster.

### inkmap.config.SATURATION_LEVEL *= 250*

Pixels at or above this 8-bit level are treated as clipped and excluded.

### inkmap.config.SUPERSAMPLES *= 8*

Sub-samples per pixel per axis when computing area coverage. A pixel’s coverage is
quantised to 1/SUPERSAMPLES\*\*2, so 4 -> 17 levels, 8 -> 65. Below 4 the quantisation
itself becomes a bias source.

### inkmap.config.TEMPLATE_MARGIN_UNITS *= 2.0*

Clear margin rendered around the ECC template, in model units. Without it the blur
kernel reflects interior content across the border and biases alignment ~0.45 px.


# _autosummary/inkmap.corpus.html.md

# inkmap.corpus

The real-photograph test corpus: 384 photographed marks in the wild, from Wikimedia Commons.

189 QR codes, 56 linear barcodes and 139 images of printed text – signs, posters,
packaging, business cards, stickers, billboards, menus, tickets, screens, inscriptions.

Synthetic scenes ([`inkmap.synth`](_autosummary/inkmap.synth.html.md#module-inkmap.synth)) are the only way to validate a *coverage* value,
because no photograph comes with per-pixel ink ground truth. But synthetic scenes cannot
tell you whether detection survives a mark printed on a curved bottle under a sodium
lamp. The two test sets answer different questions and you need both.

Only the manifest ships with the package – titles, URLs, licences and attribution,
about 200 KB. The images are fetched on demand and cached, because a few hundred MB of
photographs has no business inside a wheel, and because redistributing them would mean
carrying every attribution requirement into this repository.

Every image is CC0, public domain, CC BY or CC BY-SA. Attribution is in the manifest and
[`attribution_text()`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.attribution_text) will render it – if you publish results using these images,
use it.

> from inkmap import corpus

> corpus.kinds()                          # {‘qr’: 189, ‘barcode’: 56, ‘text’: 139}
> paths = corpus.fetch(kind=”barcode”)    # download + cache, returns local paths
> for path, meta in corpus.items(kind=”qr”):

> > …

### Module Attributes

| [`MANIFEST`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.MANIFEST)   | kind (qr/barcode/text), file, title, url, source, license, artist.   |
|-------------------------------------------------------------|----------------------------------------------------------------------|

### Functions

| [`kinds`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.kinds)()                                        | How many records of each mark kind the manifest holds.                         |
|-------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------|
| [`cache_dir`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.cache_dir)()                                    | Where fetched images live.                                                     |
| [`fetch`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.fetch)(\*[, kind, limit, dest, pace, attempts]) | Download the corpus (skipping anything already cached) and return local paths. |
| [`items`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.items)(\*[, kind, dest])                        | Yield `(path, record)` for every cached corpus image, optionally by kind.      |
| [`attribution_text`](_autosummary/inkmap.corpus.html.md#inkmap.corpus.attribution_text)([records])                    | Render the attribution block required by the CC BY / CC BY-SA images.          |

### inkmap.corpus.MANIFEST *: [list](https://docs.python.org/3/builtins/stdtypes.html#list)[[dict](https://docs.python.org/3/builtins/stdtypes.html#dict)]* *= [{'artist': 'SCJiang', 'file': 'commons_000.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_(Fuzhou_Metro).jpg', 'title': 'File:20171118 ticket by QR code payment AD at Fuzhou Railway Station (Fuzhou Metro).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cd/20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_%28Fuzhou_Metro%29.jpg/1920px-20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_%28Fuzhou_Metro%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Achim Hepp from Dortmund, Germany', 'file': 'commons_001.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:808s_%26_Heartbreak_Snap%26Send_2009.jpg', 'title': 'File:808s & Heartbreak Snap&Send 2009.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/6f/808s_%26_Heartbreak_Snap%26Send_2009.jpg/1920px-808s_%26_Heartbreak_Snap%26Send_2009.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Black~commonswiki', 'file': 'commons_002.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:ANA4938_e-ticket_to_Fukuoka_20080417.jpg', 'title': 'File:ANA4938 e-ticket to Fukuoka 20080417.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/95/ANA4938_e-ticket_to_Fukuoka_20080417.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_003.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Annie_Liu%27s_business_card,_Atech_Peripherals_20250810.jpg', 'title': "File:Annie Liu's business card, Atech Peripherals 20250810.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/39/Annie_Liu%27s_business_card%2C_Atech_Peripherals_20250810.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Shwangtianyuan', 'file': 'commons_004.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Art_wall_at_Pinglonglu_West_station-20260216.jpg', 'title': 'File:Art wall at Pinglonglu West station-20260216.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5e/Art_wall_at_Pinglonglu_West_station-20260216.jpg/1920px-Art_wall_at_Pinglonglu_West_station-20260216.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'McGov1258', 'file': 'commons_005.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg', 'title': 'File:Automatic Systems SlimLane EPR Optical Turnstile swing glass with QR reader and Elev Dest Dispatch.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/bb/Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg/1920px-Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_006.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg', 'title': 'File:Bahamut Anime Crazy promotion video wall 20160211.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fe/Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg/1920px-Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Snoopy1964', 'file': 'commons_007.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bluescreen_Windows_10.jpg', 'title': 'File:Bluescreen Windows 10.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/13/Bluescreen_Windows_10.jpg/1920px-Bluescreen_Windows_10.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_008.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Bonnet_MET_1989.88_TQR.jpg', 'title': 'File:Bonnet MET 1989.88 TQR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c5/Bonnet_MET_1989.88_TQR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TankFighter88', 'file': 'commons_009.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bus_yape_QR_payment.jpg', 'title': 'File:Bus yape QR payment.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ae/Bus_yape_QR_payment.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_010.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CWT65_ticket_6215583843452929.jpg', 'title': 'File:CWT65 ticket 6215583843452929.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/01/CWT65_ticket_6215583843452929.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Captainmorlypogi1959', 'file': 'commons_011.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg', 'title': 'File:Cabanatuan City QR Code Contact Tracing Poster against COVID19.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1d/Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg/1920px-Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_012.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg', 'title': 'File:Card and QR Code reader on a Higer KLQ6106GAEV bus in Suzhou-20260329.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d4/Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg/1920px-Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_013.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg', 'title': 'File:Card and QR Code reader on a Yutong E10 in Shanghai-20260214.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ed/Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg/1920px-Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': "Katie Crampton (Images and Logo), Amy O'Riordan (Text and information)", 'file': 'commons_014.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Celtic_Knot_Conference_Poster_Open_Call_with_QR_code_(Irish_Version).jpg', 'title': 'File:Celtic Knot Conference Poster Open Call with QR code (Irish Version).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7b/Celtic_Knot_Conference_Poster_Open_Call_with_QR_code_%28Irish_Version%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_015.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Chang_Yuan_Motor_Taipei_Branch_business_card_20210809.jpg', 'title': 'File:Chang Yuan Motor Taipei Branch business card 20210809.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/17/Chang_Yuan_Motor_Taipei_Branch_business_card_20210809.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Michał Beim', 'file': 'commons_016.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Chinese_road_sign_with_QR_code_(Hainan_2025).jpg', 'title': 'File:Chinese road sign with QR code (Hainan 2025).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/b1/Chinese_road_sign_with_QR_code_%28Hainan_2025%29.jpg/1920px-Chinese_road_sign_with_QR_code_%28Hainan_2025%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_017.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Citibank_Taiwan_business_card_20190729.jpg', 'title': 'File:Citibank Taiwan business card 20190729.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e8/Citibank_Taiwan_business_card_20190729.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_018.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CloBA_business_card_20230513.jpg', 'title': 'File:CloBA business card 20230513.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4f/CloBA_business_card_20230513.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_019.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CloBA_business_card_20250816.jpg', 'title': 'File:CloBA business card 20250816.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/36/CloBA_business_card_20250816.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Microsoft Corporation', 'file': 'commons_020.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:CrowdStrike_blue_screen_of_death.png', 'title': 'File:CrowdStrike blue screen of death.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/b6/CrowdStrike_blue_screen_of_death.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'US DOJ', 'file': 'commons_021.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:DOJ_IER_QR_Code.jpg', 'title': 'File:DOJ IER QR Code.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/06/DOJ_IER_QR_Code.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'David Shankbone', 'file': 'commons_022.jpg', 'kind': 'qr', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG', 'title': 'File:Day 21 Occupy Wall Street October 6 2011 Shankbone 8.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5a/Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG/1920px-Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_023.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:De_Huurverhoging_QR_code,_Utrecht_(2023).jpg', 'title': 'File:De Huurverhoging QR code, Utrecht (2023).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a6/De_Huurverhoging_QR_code%2C_Utrecht_%282023%29.jpg/1920px-De_Huurverhoging_QR_code%2C_Utrecht_%282023%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Mallikarjunasj', 'file': 'commons_024.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg', 'title': 'File:Digital Payments initiative -QR Code Scanning by BMTC Bengaluru in Corona Times 2020.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/90/Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg/1920px-Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_025.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg', 'title': 'File:E-CNY Payment QR Code at C-Store Fangzhong Street.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/df/E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg/1920px-E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Pseudonym1409', 'file': 'commons_026.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:EPC-QR-Code_f%C3%BCr_eine_SEPA-%C3%9Cberweisung_erstellen.png', 'title': 'File:EPC-QR-Code für eine SEPA-Überweisung erstellen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/71/EPC-QR-Code_f%C3%BCr_eine_SEPA-%C3%9Cberweisung_erstellen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Pseudonym1409', 'file': 'commons_027.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Ein_EPC-QR-Code_ist_ein_QR-Code_f%C3%BCr_eine_%C3%9Cberweisung_im_SEPA-Zahlungsverkehr.png', 'title': 'File:Ein EPC-QR-Code ist ein QR-Code für eine Überweisung im SEPA-Zahlungsverkehr.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c7/Ein_EPC-QR-Code_ist_ein_QR-Code_f%C3%BCr_eine_%C3%9Cberweisung_im_SEPA-Zahlungsverkehr.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_028.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euromast_Standard_Entry_Ticket_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_01.jpg', 'title': 'File:Euromast Standard Entry Ticket QR Code, Rotterdam-Centrum, Rotterdam (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/39/Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg/1920px-Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_029.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euromast_Standard_Entry_Ticket_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_02.jpg', 'title': 'File:Euromast Standard Entry Ticket QR Code, Rotterdam-Centrum, Rotterdam (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/96/Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg/1920px-Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_030.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euroscoop_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_01.jpg', 'title': 'File:Euroscoop QR Code, Rotterdam-Centrum, Rotterdam (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg/1920px-Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_031.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euroscoop_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_02.jpg', 'title': 'File:Euroscoop QR Code, Rotterdam-Centrum, Rotterdam (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d8/Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg/1920px-Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_032.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:FET_Taipei_Information_Park_Store_business_card_20200223.jpg', 'title': 'File:FET Taipei Information Park Store business card 20200223.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/93/FET_Taipei_Information_Park_Store_business_card_20200223.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_033.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg', 'title': 'File:Facebook QR code of Proware Multimedia official fansite on the wall 20230127.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/7b/Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg/1920px-Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_034.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Fantasy_Factory_business_card_20230225.jpg', 'title': 'File:Fantasy Factory business card 20230225.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/92/Fantasy_Factory_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_035.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg', 'title': "File:Flora Cheng's handbag and business card box 20220716.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/2e/Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg/1920px-Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Pk.over', 'file': 'commons_036.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:FutaBus_POS_QR_code_payment_screen_for_bus_tickets.jpg', 'title': 'File:FutaBus POS QR code payment screen for bus tickets.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/21/FutaBus_POS_QR_code_payment_screen_for_bus_tickets.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Conty', 'file': 'commons_037.jpg', 'kind': 'qr', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Gerobatrachus_with_prey_TQR_500.JPG', 'title': 'File:Gerobatrachus with prey TQR 500.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/37/Gerobatrachus_with_prey_TQR_500.JPG/1920px-Gerobatrachus_with_prey_TQR_500.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'LUIAHM GEEAH', 'file': 'commons_038.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg', 'title': 'File:HK Sheung Wan Post Office machine vending computer printed postal stamps QR code March 2021 SS2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/11/HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg/1920px-HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'HAOMena LAOUCIE', 'file': 'commons_039.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_01.jpg', 'title': 'File:HK TKO 將軍澳南 Tseung Kwan O South 唐俊街 21 Tong Chun Street 海翩滙 Papillons Square shop 海港酒家 Victoria Harbour Seafood Restaurant menu n paper document QR code October 2021 SS2 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/73/HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_01.jpg/1920px-thumbnail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'HAOMena LAOUCIE', 'file': 'commons_040.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_02.jpg', 'title': 'File:HK TKO 將軍澳南 Tseung Kwan O South 唐俊街 21 Tong Chun Street 海翩滙 Papillons Square shop 海港酒家 Victoria Harbour Seafood Restaurant menu n paper document QR code October 2021 SS2 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f4/HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_02.jpg/1920px-thumbnail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'SEEA Wangim 882', 'file': 'commons_041.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg', 'title': 'File:HK WC Wan Chai MTR Station art wall artworks This is Wan Chai by Jevan Chowdhury 葉萬 喬杜里 QR code November 2021 SS2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg/1920px-HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Auyang Dingyatameo', 'file': 'commons_042.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg', 'title': 'File:HK WC 灣仔 Wan Chai 香港演藝學院 HKAPA Campus 開放日 Open Day March 2019 IX2 QR Code Poster sign.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/15/HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg/1920px-HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'SUZHBSCOA', 'file': 'commons_043.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg', 'title': 'File:HK 海洋公園 Ocean Park ticket counter QR Code OEM Cool fans April 2017 IX1.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ef/HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg/1920px-HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_044.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/26/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_045.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d8/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_046.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 06.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/80/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Hawoamz WLA', 'file': 'commons_047.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg', 'title': 'File:HK 金鐘站 Admiralty MTR Station interior stairs big QR Code May 2019 IX2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c8/HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg/1920px-HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Btcprox', 'file': 'commons_048.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Hand_sanitiser_vending_machine,_2021-04-29.jpg', 'title': 'File:Hand sanitiser vending machine, 2021-04-29.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d5/Hand_sanitiser_vending_machine%2C_2021-04-29.jpg/1920px-Hand_sanitiser_vending_machine%2C_2021-04-29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Uriel Peled', 'file': 'commons_049.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Happy_valentines_Visual_QR_Code_poster.jpg', 'title': 'File:Happy valentines Visual QR Code poster.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c2/Happy_valentines_Visual_QR_Code_poster.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_050.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Llys_Owain,_Llanfairfechan_-_geograph.org.uk_-_6299718.jpg', 'title': 'File:HiPoints information QR code at Llys Owain, Llanfairfechan - geograph.org.uk - 6299718.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/38/HiPoints_information_QR_code_at_Llys_Owain%2C_Llanfairfechan_-_geograph.org.uk_-_6299718.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_051.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Penrhyn_Hall,_Bangor_-_geograph.org.uk_-_7738503.jpg', 'title': 'File:HiPoints information QR code at Penrhyn Hall, Bangor - geograph.org.uk - 7738503.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/dd/HiPoints_information_QR_code_at_Penrhyn_Hall%2C_Bangor_-_geograph.org.uk_-_7738503.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_052.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Plas_Mawr,_Conwy_-_geograph.org.uk_-_6461751.jpg', 'title': 'File:HiPoints information QR code at Plas Mawr, Conwy - geograph.org.uk - 6461751.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/1d/HiPoints_information_QR_code_at_Plas_Mawr%2C_Conwy_-_geograph.org.uk_-_6461751.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_053.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_The_Heath,_Llanfairfechan_-_geograph.org.uk_-_6302813.jpg', 'title': 'File:HiPoints information QR code at The Heath, Llanfairfechan - geograph.org.uk - 6302813.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/5/5d/HiPoints_information_QR_code_at_The_Heath%2C_Llanfairfechan_-_geograph.org.uk_-_6302813.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_054.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_The_Llangollen,_Bethesda_-_geograph.org.uk_-_6176776.jpg', 'title': 'File:HiPoints information QR code at The Llangollen, Bethesda - geograph.org.uk - 6176776.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f3/HiPoints_information_QR_code_at_The_Llangollen%2C_Bethesda_-_geograph.org.uk_-_6176776.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_055.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_railway_station,_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg', 'title': 'File:HiPoints information QR code at railway station, Penmaenmawr - geograph.org.uk - 3043922.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/dc/HiPoints_information_QR_code_at_railway_station%2C_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg/1920px-HiPoints_information_QR_code_at_railway_station%2C_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_056.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_Drill_Hall,_Llandudno_-_geograph.org.uk_-_6579612.jpg', 'title': 'File:HiPoints information QR code at the Drill Hall, Llandudno - geograph.org.uk - 6579612.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/47/HiPoints_information_QR_code_at_the_Drill_Hall%2C_Llandudno_-_geograph.org.uk_-_6579612.jpg/1920px-HiPoints_information_QR_code_at_the_Drill_Hall%2C_Llandudno_-_geograph.org.uk_-_6579612.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_057.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_Panton_Arms,_Pentraeth_-_geograph.org.uk_-_7562892.jpg', 'title': 'File:HiPoints information QR code at the Panton Arms, Pentraeth - geograph.org.uk - 7562892.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/1a/HiPoints_information_QR_code_at_the_Panton_Arms%2C_Pentraeth_-_geograph.org.uk_-_7562892.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_058.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_cenotaph,_Bethesda_-_geograph.org.uk_-_6165275.jpg', 'title': 'File:HiPoints information QR code at the cenotaph, Bethesda - geograph.org.uk - 6165275.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/8b/HiPoints_information_QR_code_at_the_cenotaph%2C_Bethesda_-_geograph.org.uk_-_6165275.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_059.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_war_memorial,_Dwygyfylchi_-_geograph.org.uk_-_7938837.jpg', 'title': 'File:HiPoints information QR code at the war memorial, Dwygyfylchi - geograph.org.uk - 7938837.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c1/HiPoints_information_QR_code_at_the_war_memorial%2C_Dwygyfylchi_-_geograph.org.uk_-_7938837.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_060.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_war_memorial,_Llanfairfechan_-_geograph.org.uk_-_6265621.jpg', 'title': 'File:HiPoints information QR code at the war memorial, Llanfairfechan - geograph.org.uk - 6265621.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/ba/HiPoints_information_QR_code_at_the_war_memorial%2C_Llanfairfechan_-_geograph.org.uk_-_6265621.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_061.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_for_the_Church_Institute,_Llanfairfechan_-_geograph.org.uk_-_6238154.jpg', 'title': 'File:HiPoints information QR code for the Church Institute, Llanfairfechan - geograph.org.uk - 6238154.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e8/HiPoints_information_QR_code_for_the_Church_Institute%2C_Llanfairfechan_-_geograph.org.uk_-_6238154.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_062.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_for_the_old_school,_Llanrhos_-_geograph.org.uk_-_6540288.jpg', 'title': 'File:HiPoints information QR code for the old school, Llanrhos - geograph.org.uk - 6540288.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5b/HiPoints_information_QR_code_for_the_old_school%2C_Llanrhos_-_geograph.org.uk_-_6540288.jpg/1920px-HiPoints_information_QR_code_for_the_old_school%2C_Llanrhos_-_geograph.org.uk_-_6540288.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_063.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_Lower_Gate_Street,_Conwy_-_geograph.org.uk_-_3126912.jpg', 'title': 'File:HiPoints information QR code on Lower Gate Street, Conwy - geograph.org.uk - 3126912.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/49/HiPoints_information_QR_code_on_Lower_Gate_Street%2C_Conwy_-_geograph.org.uk_-_3126912.jpg/1920px-HiPoints_information_QR_code_on_Lower_Gate_Street%2C_Conwy_-_geograph.org.uk_-_3126912.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_064.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_sea_wall,_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg', 'title': 'File:HiPoints information QR code on sea wall, Penrhyn Bay - geograph.org.uk - 2984830.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/4b/HiPoints_information_QR_code_on_sea_wall%2C_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg/1920px-HiPoints_information_QR_code_on_sea_wall%2C_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_065.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_the_Promenade,_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg', 'title': 'File:HiPoints information QR code on the Promenade, Penmaenmawr - geograph.org.uk - 3054754.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f9/HiPoints_information_QR_code_on_the_Promenade%2C_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg/1920px-HiPoints_information_QR_code_on_the_Promenade%2C_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Krzysztof Popławski', 'file': 'commons_066.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club,_Kazimierz_Dolny,_June_2025,_SOULinPIX_087.jpg', 'title': 'File:Historic Jatki and Trzeci Ksiezyc Dwa Brzegi festival club, Kazimierz Dolny, June 2025, SOULinPIX 087.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/af/Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club%2C_Kazimierz_Dolny%2C_June_2025%2C_SOULinPIX_087.jpg/1920px-Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club%2C_Kazimierz_Dolny%2C_June_2025%2C_SOULinPIX_087.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'OathOn', 'file': 'commons_067.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park,_Chatham,_Kent,_England_-_4_October_2025.jpg', 'title': 'File:Hozah automatic parking payment sign with QR code on Pentagon Shopping Centre roof car park, Chatham, Kent, England - 4 October 2025.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/73/Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park%2C_Chatham%2C_Kent%2C_England_-_4_October_2025.jpg/1920px-Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park%2C_Chatham%2C_Kent%2C_England_-_4_October_2025.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Syced', 'file': 'commons_068.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Huge_QR_code_billboard_in_central_Shibuya,_readable_even_behind_trees.jpg', 'title': 'File:Huge QR code billboard in central Shibuya, readable even behind trees.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/3d/Huge_QR_code_billboard_in_central_Shibuya%2C_readable_even_behind_trees.jpg/1920px-Huge_QR_code_billboard_in_central_Shibuya%2C_readable_even_behind_trees.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jürgen Howaldt', 'file': 'commons_069.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0 de', 'source': 'https://commons.wikimedia.org/wiki/File:Infotafel_-_Forum_am_Wall_(Lage).jpg', 'title': 'File:Infotafel - Forum am Wall (Lage).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/63/Infotafel_-_Forum_am_Wall_%28Lage%29.jpg/1920px-Infotafel_-_Forum_am_Wall_%28Lage%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jürgen Howaldt', 'file': 'commons_070.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0 de', 'source': 'https://commons.wikimedia.org/wiki/File:Infotafel_-_Gesch%C3%A4ftshaus_-_Am_Wall_175-177_QR.jpg', 'title': 'File:Infotafel - Geschäftshaus - Am Wall 175-177 QR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/cb/Infotafel_-_Gesch%C3%A4ftshaus_-_Am_Wall_175-177_QR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sonixrulerz', 'file': 'commons_071.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg', 'title': 'File:Ingenico Desk 5000 Payment Screen NETS SG.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg/1920px-Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sonixrulerz', 'file': 'commons_072.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_ICT250_Menu_Screen_NETS_SG.jpg', 'title': 'File:Ingenico ICT250 Menu Screen NETS SG.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/65/Ingenico_ICT250_Menu_Screen_NETS_SG.jpg/1920px-Ingenico_ICT250_Menu_Screen_NETS_SG.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sonixrulerz', 'file': 'commons_073.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_ISC250_Payment_NETS_QR.jpg', 'title': 'File:Ingenico ISC250 Payment NETS QR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c0/Ingenico_ISC250_Payment_NETS_QR.jpg/1920px-Ingenico_ISC250_Payment_NETS_QR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'VulcanSphere', 'file': 'commons_074.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_(2026-04-05).jpg', 'title': 'File:Ingenico Move 2500 payment terminal showing QRIS QR code for payment (2026-04-05).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_%282026-04-05%29.jpg/1920px-Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_%282026-04-05%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'The Japan Racing Association', 'file': 'commons_075.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:JRA_Fukushima_QR_betting_ticket_20110925.jpg', 'title': 'File:JRA Fukushima QR betting ticket 20110925.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/d6/JRA_Fukushima_QR_betting_ticket_20110925.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Nicolas1981', 'file': 'commons_076.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Japan-qr-code-billboard.jpg', 'title': 'File:Japan-qr-code-billboard.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/Japan-qr-code-billboard.jpg/1920px-Japan-qr-code-billboard.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Alexis Rondeau from L.E.S., USA', 'file': 'commons_077.jpg', 'kind': 'qr', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Japanese_poster_with_QR_codes.jpg', 'title': 'File:Japanese poster with QR codes.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/81/Japanese_poster_with_QR_codes.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_078.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kadorin_Hitomi%27s_business_card_20230225.jpg', 'title': "File:Kadorin Hitomi's business card 20230225.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/70/Kadorin_Hitomi%27s_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_079.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kamoto_Nyugyou_business_card_20230225.jpg', 'title': 'File:Kamoto Nyugyou business card 20230225.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e2/Kamoto_Nyugyou_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_080.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kitamura%27s_business_card_20241012.jpg', 'title': "File:Kitamura's business card 20241012.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/ed/Kitamura%27s_business_card_20241012.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_081.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Koopgoot_festivals_greenscreen_with_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2021)_01.jpg', 'title': 'File:Koopgoot festivals greenscreen with QR Code, Rotterdam-Centrum, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cb/Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_01.jpg/1920px-Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_082.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Koopgoot_festivals_greenscreen_with_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2021)_02.jpg', 'title': 'File:Koopgoot festivals greenscreen with QR Code, Rotterdam-Centrum, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c2/Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_02.jpg/1920px-Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Zoomvisual', 'file': 'commons_083.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:LED_Display_Boards_-_LED_Display_Screens_%26_Video_Wall,_Digital_Touch_Screen_Singapore.jpg', 'title': 'File:LED Display Boards - LED Display Screens & Video Wall, Digital Touch Screen Singapore.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/3c/LED_Display_Boards_-_LED_Display_Screens_%26_Video_Wall%2C_Digital_Touch_Screen_Singapore.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_084.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Lien_Cheng_Saxophone_chairperson%27s_business_card_20250810.jpg', 'title': "File:Lien Cheng Saxophone chairperson's business card 20250810.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/29/Lien_Cheng_Saxophone_chairperson%27s_business_card_20250810.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Chenspec', 'file': 'commons_085.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel,_April_2024_02.jpg', 'title': 'File:Logo of the Ministry of Agriculture on food products in Israel, April 2024 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/25/Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_02.jpg/1920px-Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_086.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel,_April_2024_03.jpg', 'title': 'File:Logo of the Ministry of Agriculture on food products in Israel, April 2024 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_03.jpg/1920px-Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Centers for Disease Control and Prevention', 'file': 'commons_087.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:MERS_health_advisory_poster.png', 'title': 'File:MERS health advisory poster.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/32/MERS_health_advisory_poster.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': '', 'file': 'commons_088.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Mantle_MET_CI50.36_TQR.jpg', 'title': 'File:Mantle MET CI50.36 TQR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/ff/Mantle_MET_CI50.36_TQR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'RG72', 'file': 'commons_089.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Memortabulo_sur_domo_N_36_en_strato_Respubliko_(Tjumeno).jpg', 'title': 'File:Memortabulo sur domo N 36 en strato Respubliko (Tjumeno).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cf/Memortabulo_sur_domo_N_36_en_strato_Respubliko_%28Tjumeno%29.jpg/1920px-Memortabulo_sur_domo_N_36_en_strato_Respubliko_%28Tjumeno%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_090.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg', 'title': "File:MengYang's business card at Expo Dome court yard 20260530.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/29/MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg/1920px-MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_091.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Menu_American_Coffee_QR_Codes,_The_Hague_(2023)_01.jpg', 'title': 'File:Menu American Coffee QR Codes, The Hague (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_01.jpg/1920px-Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_092.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Menu_American_Coffee_QR_Codes,_The_Hague_(2023)_02.jpg', 'title': 'File:Menu American Coffee QR Codes, The Hague (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/85/Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_02.jpg/1920px-Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_093.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Mizohyu.JPG', 'title': 'File:Mizohyu.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a9/Mizohyu.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Elliott Brown from Birmingham, United Kingdom', 'file': 'commons_094.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Monmouth_Museum_-_Priory_Street,_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_(19129243896).jpg', 'title': 'File:Monmouth Museum - Priory Street, Monmouth - Monmouthpedia - Wikipedia QR Code (19129243896).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/Monmouth_Museum_-_Priory_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_%2819129243896%29.jpg/1920px-Monmouth_Museum_-_Priory_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_%2819129243896%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Retired electrician', 'file': 'commons_095.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Moscow,_%27Assaulting_fare_officers_is_a_crime%27,_Dec_2025_03_crop.jpg', 'title': "File:Moscow, 'Assaulting fare officers is a crime', Dec 2025 03 crop.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/01/Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03_crop.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Retired electrician', 'file': 'commons_096.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Moscow,_%27Assaulting_fare_officers_is_a_crime%27,_Dec_2025_03.jpg', 'title': "File:Moscow, 'Assaulting fare officers is a crime', Dec 2025 03.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/6b/Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03.jpg/1920px-Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tony Webster from Minneapolis, Minnesota, United States', 'file': 'commons_097.jpg', 'kind': 'qr', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve,_Minnesota_(28519465928).jpg', 'title': 'File:Munzee Scavenger Hunt Game QR Code Sticker - Spring Lake Park Reserve, Minnesota (28519465928).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve%2C_Minnesota_%2828519465928%29.jpg/1920px-Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve%2C_Minnesota_%2828519465928%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Aisano', 'file': 'commons_098.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:M%C3%A1te_to_v_kapse.jpeg', 'title': 'File:Máte to v kapse.jpeg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/82/M%C3%A1te_to_v_kapse.jpeg/1920px-M%C3%A1te_to_v_kapse.jpeg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Crookesmoor', 'file': 'commons_099.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:NHS_COVID-19_QR_code_poster.jpg', 'title': 'File:NHS COVID-19 QR code poster.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/7b/NHS_COVID-19_QR_code_poster.jpg/1920px-NHS_COVID-19_QR_code_poster.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_100.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Nuria_Train_Ticket_2021.jpg', 'title': 'File:Nuria Train Ticket 2021.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fc/Nuria_Train_Ticket_2021.jpg/1920px-Nuria_Train_Ticket_2021.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Oceantownshipaction', 'file': 'commons_101.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Ocean_Township_Action_QR_Code_Flyer.jpg', 'title': 'File:Ocean Township Action QR Code Flyer.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/13/Ocean_Township_Action_QR_Code_Flyer.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Painjet', 'file': 'commons_102.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_(1).jpg', 'title': 'File:Passengers exit or enter Wuhan Metro system by QR code (1).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c8/Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_%281%29.jpg/1920px-Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_%281%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sonixrulerz', 'file': 'commons_103.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Payment_Terminals_Used_By_NETS_SG.png', 'title': 'File:Payment Terminals Used By NETS SG.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e6/Payment_Terminals_Used_By_NETS_SG.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_104.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Pizza_Hut_pizza_box_sticker_20220110.jpg', 'title': 'File:Pizza Hut pizza box sticker 20220110.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/b6/Pizza_Hut_pizza_box_sticker_20220110.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Ministry of Health, Labour and Welfare', 'file': 'commons_105.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Poster_of_Contact_Confirming_Application_COCOA.jpg', 'title': 'File:Poster of Contact Confirming Application COCOA.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ac/Poster_of_Contact_Confirming_Application_COCOA.jpg/1920px-Poster_of_Contact_Confirming_Application_COCOA.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jarred Crowe', 'file': 'commons_106.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_Check_Poster_at_South_Geelong.jpg', 'title': 'File:QR Code Check Poster at South Geelong.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/34/QR_Code_Check_Poster_at_South_Geelong.jpg/1920px-QR_Code_Check_Poster_at_South_Geelong.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Mr.ちゅらさん', 'file': 'commons_107.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg', 'title': 'File:QR Code Ticket Gate at Konoikeshinden Station.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ea/QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg/1920px-QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Denkhenk', 'file': 'commons_108.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_wine_bottle_Saxony.jpg', 'title': 'File:QR Code wine bottle Saxony.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/eb/QR_Code_wine_bottle_Saxony.jpg/1920px-QR_Code_wine_bottle_Saxony.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Aaron Parecki', 'file': 'commons_109.jpg', 'kind': 'qr', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Codez.jpg', 'title': 'File:QR Codez.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/QR_Codez.jpg/1920px-QR_Codez.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Yoh-Plus', 'file': 'commons_110.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Ticket_for_Kitakyushu_Urban_Monorail.jpg', 'title': 'File:QR Ticket for Kitakyushu Urban Monorail.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/82/QR_Ticket_for_Kitakyushu_Urban_Monorail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TheIndianExpress', 'file': 'commons_111.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_based_ticket_-_DMRC.jpg', 'title': 'File:QR based ticket - DMRC.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a4/QR_based_ticket_-_DMRC.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'خالد محمود', 'file': 'commons_112.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_cide_of_my_Business_Card.png', 'title': 'File:QR cide of my Business Card.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f4/QR_cide_of_my_Business_Card.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_113.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign,_Charlois,_Rotterdam_(2021)_01.jpg', 'title': 'File:QR code Gemeente Rotterdam Stadsbeheer Gemaal 0026 sign, Charlois, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/ca/QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_01.jpg/1920px-QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_114.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign,_Charlois,_Rotterdam_(2021)_02.jpg', 'title': 'File:QR code Gemeente Rotterdam Stadsbeheer Gemaal 0026 sign, Charlois, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/2e/QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_02.jpg/1920px-QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_115.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Tsukubahotel_photo_from_screen.jpg', 'title': 'File:QR code Tsukubahotel photo from screen.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/QR_code_Tsukubahotel_photo_from_screen.jpg/1920px-QR_code_Tsukubahotel_photo_from_screen.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_116.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Tsukubahotel_screenshot_of_photo_from_screen.png', 'title': 'File:QR code Tsukubahotel screenshot of photo from screen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/3f/QR_code_Tsukubahotel_screenshot_of_photo_from_screen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'FlippyFlink', 'file': 'commons_117.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Wi-Fi_mobile_phone_camera_auto_recognition.png', 'title': 'File:QR code Wi-Fi mobile phone camera auto recognition.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/81/QR_code_Wi-Fi_mobile_phone_camera_auto_recognition.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_118.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_at_Museum_of_contemporary_art.JPG', 'title': 'File:QR code at Museum of contemporary art.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/48/QR_code_at_Museum_of_contemporary_art.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Flrngrds', 'file': 'commons_119.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_guestbook_sign_at_a_wedding.png', 'title': 'File:QR code guestbook sign at a wedding.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a3/QR_code_guestbook_sign_at_a_wedding.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_120.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_is_on_the_wall.JPG', 'title': 'File:QR code is on the wall.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/44/QR_code_is_on_the_wall.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sharon Hahn Darlin', 'file': 'commons_121.jpg', 'kind': 'qr', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_menu,_Restautante_Kinich,_Izamal,_Yucatan,_Mexico.jpg', 'title': 'File:QR code menu, Restautante Kinich, Izamal, Yucatan, Mexico.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/QR_code_menu%2C_Restautante_Kinich%2C_Izamal%2C_Yucatan%2C_Mexico.jpg/1920px-QR_code_menu%2C_Restautante_Kinich%2C_Izamal%2C_Yucatan%2C_Mexico.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'U.S. Fish and Wildlife Service Headquarters', 'file': 'commons_122.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_business_cards_(6878597700).jpg', 'title': 'File:QR code on business cards (6878597700).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5b/QR_code_on_business_cards_%286878597700%29.jpg/1920px-QR_code_on_business_cards_%286878597700%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_123.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_01.jpg', 'title': 'File:QR code on food products in Israel 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/e3/QR_code_on_food_products_in_Israel_01.jpg/1920px-QR_code_on_food_products_in_Israel_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_124.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_04.jpg', 'title': 'File:QR code on food products in Israel 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/92/QR_code_on_food_products_in_Israel_04.jpg/1920px-QR_code_on_food_products_in_Israel_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_125.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_05.jpg', 'title': 'File:QR code on food products in Israel 05.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/QR_code_on_food_products_in_Israel_05.jpg/1920px-QR_code_on_food_products_in_Israel_05.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Thomas Nugent', 'file': 'commons_126.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_tram_ticket_activator_(geograph_4018212).jpg', 'title': 'File:QR code tram ticket activator (geograph 4018212).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7a/QR_code_tram_ticket_activator_%28geograph_4018212%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Tim2007viatge', 'file': 'commons_127.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_with_partly_japanese_text_not_in_QR_kanji_mode.png', 'title': 'File:QR code with partly japanese text not in QR kanji mode.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/bf/QR_code_with_partly_japanese_text_not_in_QR_kanji_mode.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_128.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code.JPG', 'title': 'File:QR code.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4a/QR_code.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Harald Groven', 'file': 'commons_129.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_codes_for_mobile_pay_in_China.jpg', 'title': 'File:QR codes for mobile pay in China.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c3/QR_codes_for_mobile_pay_in_China.jpg/1920px-QR_codes_for_mobile_pay_in_China.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'U.S. Fish and Wildlife Service Headquarters', 'file': 'commons_130.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_codes_on_refuge_staff_business_cards.jpg', 'title': 'File:QR codes on refuge staff business cards.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/QR_codes_on_refuge_staff_business_cards.jpg/1920px-QR_codes_on_refuge_staff_business_cards.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'M3zzz00', 'file': 'commons_131.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_kod_za_kupnju_digitalne_ZET_karte.jpg', 'title': 'File:QR kod za kupnju digitalne ZET karte.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f8/QR_kod_za_kupnju_digitalne_ZET_karte.jpg/1920px-QR_kod_za_kupnju_digitalne_ZET_karte.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Christian Michelides', 'file': 'commons_132.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_(Steyr).jpg', 'title': 'File:QR-Code Stolperstein für Luise Kohn (Steyr).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ef/QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_%28Steyr%29.jpg/1920px-QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_%28Steyr%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Flrngrds', 'file': 'commons_133.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR-code_guestbook_at_a_wedding_reception.jpg', 'title': 'File:QR-code guestbook at a wedding reception.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/34/QR-code_guestbook_at_a_wedding_reception.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sayvhior', 'file': 'commons_134.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr_code_embedded_poster_for_publicity.png', 'title': 'File:Qr code embedded poster for publicity.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ad/Qr_code_embedded_poster_for_publicity.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Jbuket', 'file': 'commons_135.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-nyvky.png', 'title': 'File:Qr-nyvky.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/61/Qr-nyvky.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Jbuket', 'file': 'commons_136.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-ticket_Kyiv_09-2025.jpg', 'title': 'File:Qr-ticket Kyiv 09-2025.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a1/Qr-ticket_Kyiv_09-2025.jpg/1920px-Qr-ticket_Kyiv_09-2025.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jbuket', 'file': 'commons_137.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-ticket_Kyiv_2023.jpg', 'title': 'File:Qr-ticket Kyiv 2023.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/9b/Qr-ticket_Kyiv_2023.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Dgho', 'file': 'commons_138.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quarantine_Vinnytsia_2.jpg', 'title': 'File:Quarantine Vinnytsia 2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/0/09/Quarantine_Vinnytsia_2.jpg/1920px-Quarantine_Vinnytsia_2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_139.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_01.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/44/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_01.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_140.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_02.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c7/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_02.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_141.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_03.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_03.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_142.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_04.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/17/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_04.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_143.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Robe_%C3%A0_l%27Anglaise_MET_2014.138a,_b_TQR_B.jpg', 'title': "File:Robe à l'Anglaise MET 2014.138a, b TQR B.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/22/Robe_%C3%A0_l%27Anglaise_MET_2014.138a%2C_b_TQR_B.jpg/1920px-Robe_%C3%A0_l%27Anglaise_MET_2014.138a%2C_b_TQR_B.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Joshis.wiki', 'file': 'commons_144.jpg', 'kind': 'qr', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:SPAYD_stored_in_the_QR_code.png', 'title': 'File:SPAYD stored in the QR code.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e5/SPAYD_stored_in_the_QR_code.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Cedric Neve', 'file': 'commons_145.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Sample_EPC_QR_code.png', 'title': 'File:Sample EPC QR code.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/6c/Sample_EPC_QR_code.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TonnyTW 0907P', 'file': 'commons_146.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Shi_Jie_Soymilk_King_menu_20240904.jpg', 'title': 'File:Shi Jie Soymilk King menu 20240904.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/07/Shi_Jie_Soymilk_King_menu_20240904.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Nicolas1981', 'file': 'commons_147.jpg', 'kind': 'qr', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Shibuya-giant-barcode.jpg', 'title': 'File:Shibuya-giant-barcode.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/aa/Shibuya-giant-barcode.jpg/1920px-Shibuya-giant-barcode.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_148.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sophia_Vera_Lu%27s_business_card_20241012.jpg', 'title': "File:Sophia Vera Lu's business card 20241012.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/d9/Sophia_Vera_Lu%27s_business_card_20241012.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Chenspec', 'file': 'commons_149.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_01.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ec/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_01.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_150.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_02.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/20/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_02.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_151.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_03.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f9/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_03.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_152.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_04.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_04.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_153.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_07.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 07.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a4/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_07.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_07.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_154.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_08.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 08.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_08.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_08.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_155.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_09.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 09.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/14/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_09.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_09.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_156.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_10.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 10.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/62/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_10.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_10.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_157.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_12.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 12.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/50/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_12.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_12.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_158.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_13.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 13.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/43/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_13.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_13.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_159.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_16.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 16.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_16.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_16.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Yoh-Plus', 'file': 'commons_160.jpg', 'kind': 'qr', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:TQRCode_by_Keikyu2112.jpg', 'title': 'File:TQRCode by Keikyu2112.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/2c/TQRCode_by_Keikyu2112.jpg/1920px-TQRCode_by_Keikyu2112.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_161.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Taiwan-Hot_business_card_20230225.jpg', 'title': 'File:Taiwan-Hot business card 20230225.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/5/59/Taiwan-Hot_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Elliott Brown from Birmingham, United Kingdom', 'file': 'commons_162.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:The_Angel_Hotel_Angel_Inn_-_St_Mary%27s_Street,_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_sign_(19152199162).jpg', 'title': "File:The Angel Hotel Angel Inn - St Mary's Street, Monmouth - Monmouthpedia - Wikipedia QR Code sign (19152199162).jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f2/The_Angel_Hotel_Angel_Inn_-_St_Mary%27s_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_sign_%2819152199162%29.jpg/1920px-The_Angel_Hotel_Angel_Inn_-_St_Mary%27s_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_sign_%2819152199162%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'OwenBlacker', 'file': 'commons_163.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:The_Unforgotten,_outside_The_Young_Vic,_2021-02-25,_photo_7.jpg', 'title': 'File:The Unforgotten, outside The Young Vic, 2021-02-25, photo 7.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/dd/The_Unforgotten%2C_outside_The_Young_Vic%2C_2021-02-25%2C_photo_7.jpg/1920px-The_Unforgotten%2C_outside_The_Young_Vic%2C_2021-02-25%2C_photo_7.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_164.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Tram_ticket_QR_code,_Hillegersberg,_Rotterdam_(2023)_01.jpg', 'title': 'File:Tram ticket QR code, Hillegersberg, Rotterdam (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/75/Tram_ticket_QR_code%2C_Hillegersberg%2C_Rotterdam_%282023%29_01.jpg/1920px-Tram_ticket_QR_code%2C_Hillegersberg%2C_Rotterdam_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_165.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Tram_ticket_QR_code,_Hillegersberg,_Rotterdam_(2023)_02.jpg', 'title': 'File:Tram ticket QR code, Hillegersberg, Rotterdam (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/b2/Tram_ticket_QR_code%2C_Hillegersberg%2C_Rotterdam_%282023%29_02.jpg/1920px-Tram_ticket_QR_code%2C_Hillegersberg%2C_Rotterdam_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_166.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Tukuyomi_Maid_Caf%C3%A9_QR_codes_and_Bugcat_Capoo_backpack_at_BYOC_Stage_20251115.jpg', 'title': 'File:Tukuyomi Maid Café QR codes and Bugcat Capoo backpack at BYOC Stage 20251115.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/26/Tukuyomi_Maid_Caf%C3%A9_QR_codes_and_Bugcat_Capoo_backpack_at_BYOC_Stage_20251115.jpg/1280px-Tukuyomi_Maid_Caf%C3%A9_QR_codes_and_Bugcat_Capoo_backpack_at_BYOC_Stage_20251115.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_167.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code,_Ommoord,_Rotterdam_(2021)_01.jpg', 'title': 'File:Vaccin staatsgeheim? SARS-CoV-2 misinformation QR Code, Ommoord, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/7e/Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code%2C_Ommoord%2C_Rotterdam_%282021%29_01.jpg/1920px-Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code%2C_Ommoord%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_168.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code,_Ommoord,_Rotterdam_(2021)_02.jpg', 'title': 'File:Vaccin staatsgeheim? SARS-CoV-2 misinformation QR Code, Ommoord, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/36/Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code%2C_Ommoord%2C_Rotterdam_%282021%29_02.jpg/1920px-Vaccin_staatsgeheim%3F_SARS-CoV-2_misinformation_QR_Code%2C_Ommoord%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_169.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vegan_food_labeling_on_products_in_Israel,_April_2024_01.jpg', 'title': 'File:Vegan food labeling on products in Israel, April 2024 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/61/Vegan_food_labeling_on_products_in_Israel%2C_April_2024_01.jpg/1920px-Vegan_food_labeling_on_products_in_Israel%2C_April_2024_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_170.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vegan_food_labeling_on_products_in_Israel,_April_2024_02.jpg', 'title': 'File:Vegan food labeling on products in Israel, April 2024 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/8e/Vegan_food_labeling_on_products_in_Israel%2C_April_2024_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Chenspec', 'file': 'commons_171.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vegan_food_labeling_on_products_in_Israel,_April_2024_03.jpg', 'title': 'File:Vegan food labeling on products in Israel, April 2024 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/42/Vegan_food_labeling_on_products_in_Israel%2C_April_2024_03.jpg/1920px-Vegan_food_labeling_on_products_in_Israel%2C_April_2024_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_172.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Vegan_food_labeling_on_products_in_Israel,_April_2024_13.jpg', 'title': 'File:Vegan food labeling on products in Israel, April 2024 13.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/Vegan_food_labeling_on_products_in_Israel%2C_April_2024_13.jpg/1920px-Vegan_food_labeling_on_products_in_Israel%2C_April_2024_13.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_173.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Veronica_Chen%27s_business_card_20220421.jpg', 'title': "File:Veronica Chen's business card 20220421.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/61/Veronica_Chen%27s_business_card_20220421.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_174.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections,_Winschoten_(2023)_01.jpg', 'title': 'File:Volt poster as the only political poster on a billboard designated for elections, Winschoten (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/4a/Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_01.jpg/1920px-Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_175.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections,_Winschoten_(2023)_02.jpg', 'title': 'File:Volt poster as the only political poster on a billboard designated for elections, Winschoten (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/ff/Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_02.jpg/1920px-Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_176.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections,_Winschoten_(2023)_03.jpg', 'title': 'File:Volt poster as the only political poster on a billboard designated for elections, Winschoten (2023) 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/14/Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_03.jpg/1920px-Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_177.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections,_Winschoten_(2023)_04.jpg', 'title': 'File:Volt poster as the only political poster on a billboard designated for elections, Winschoten (2023) 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/bc/Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_04.jpg/1920px-Volt_poster_as_the_only_political_poster_on_a_billboard_designated_for_elections%2C_Winschoten_%282023%29_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_178.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Wat_vindt_u_van_uw_vaccinatie%3F_QR_Code,_Feijenoord,_Rotterdam_(2021)_01.jpg', 'title': 'File:Wat vindt u van uw vaccinatie? QR Code, Feijenoord, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/3c/Wat_vindt_u_van_uw_vaccinatie%3F_QR_Code%2C_Feijenoord%2C_Rotterdam_%282021%29_01.jpg/1920px-Wat_vindt_u_van_uw_vaccinatie%3F_QR_Code%2C_Feijenoord%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Benoit Rochon', 'file': 'commons_179.jpg', 'kind': 'qr', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Wlm-Canada-QR-code-black.png', 'title': 'File:Wlm-Canada-QR-code-black.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/94/Wlm-Canada-QR-code-black.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Im Fokus', 'file': 'commons_180.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Wuppertal,_Wall_12,_Eingang_Schl%C3%B6ssersgasse.jpg', 'title': 'File:Wuppertal, Wall 12, Eingang Schlössersgasse.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f1/Wuppertal%2C_Wall_12%2C_Eingang_Schl%C3%B6ssersgasse.jpg/1920px-Wuppertal%2C_Wall_12%2C_Eingang_Schl%C3%B6ssersgasse.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_181.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Yingding_Office,_Allianz_Taiwan_Life_business_card_20200711.jpg', 'title': 'File:Yingding Office, Allianz Taiwan Life business card 20200711.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f2/Yingding_Office%2C_Allianz_Taiwan_Life_business_card_20200711.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Queen Asali', 'file': 'commons_182.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:ZA_Mascot_Poster_with_QR_code.png', 'title': 'File:ZA Mascot Poster with QR code.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/ZA_Mascot_Poster_with_QR_code.png/1920px-ZA_Mascot_Poster_with_QR_code.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Cedric Neve', 'file': 'commons_183.jpg', 'kind': 'qr', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Zahlen_mit_Code_-_QR_code_sample.png', 'title': 'File:Zahlen mit Code - QR code sample.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e4/Zahlen_mit_Code_-_QR_code_sample.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'lazy fri13th', 'file': 'commons_184.jpg', 'kind': 'qr', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:%E3%82%B5%E3%83%9E%E3%83%BC_%E3%82%A8%E3%83%B3%E3%82%B8%E3%82%A7%E3%83%AB_(53945716462).jpg', 'title': 'File:サマー エンジェル (53945716462).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/77/%E3%82%B5%E3%83%9E%E3%83%BC_%E3%82%A8%E3%83%B3%E3%82%B8%E3%82%A7%E3%83%AB_%2853945716462%29.jpg/1920px-%E3%82%B5%E3%83%9E%E3%83%BC_%E3%82%A8%E3%83%B3%E3%82%B8%E3%82%A7%E3%83%AB_%2853945716462%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'nakashi from Chofu, Tokyo, JAPAN', 'file': 'commons_185.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:%E3%83%84%E3%82%A4%E3%83%83%E3%82%BF%E3%83%BC_%E9%99%90%E5%AE%9A_15%E9%A3%9F%E3%81%8F%E3%82%89%E3%81%84_(26927523267).jpg', 'title': 'File:ツイッター 限定 15食くらい (26927523267).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fe/%E3%83%84%E3%82%A4%E3%83%83%E3%82%BF%E3%83%BC_%E9%99%90%E5%AE%9A_15%E9%A3%9F%E3%81%8F%E3%82%89%E3%81%84_%2826927523267%29.jpg/1920px-%E3%83%84%E3%82%A4%E3%83%83%E3%82%BF%E3%83%BC_%E9%99%90%E5%AE%9A_15%E9%A3%9F%E3%81%8F%E3%82%89%E3%81%84_%2826927523267%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'akiko yanagawa', 'file': 'commons_186.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:%E3%83%94%E3%83%8E_(49492641511).jpg', 'title': 'File:ピノ (49492641511).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/6d/%E3%83%94%E3%83%8E_%2849492641511%29.jpg/1920px-%E3%83%94%E3%83%8E_%2849492641511%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Odyssey', 'file': 'commons_187.jpg', 'kind': 'qr', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:%E6%96%87%E5%8C%96%E6%94%BE%E9%80%81%E3%81%AE%E5%A4%96%E5%A3%81_(235006424).jpg', 'title': 'File:文化放送の外壁 (235006424).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/42/%E6%96%87%E5%8C%96%E6%94%BE%E9%80%81%E3%81%AE%E5%A4%96%E5%A3%81_%28235006424%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'NatsuTV', 'file': 'commons_188.jpg', 'kind': 'qr', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:%E9%98%AA%E7%A5%9E%E6%94%B9%E6%9C%AD%E6%A9%9FQR%E3%82%AF%E3%83%AC%E3%82%B8%E3%83%83%E3%83%88%E3%82%BF%E3%83%83%E3%83%81%E9%83%A8%E5%88%86.jpg', 'title': 'File:阪神改札機QRクレジットタッチ部分.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f3/%E9%98%AA%E7%A5%9E%E6%94%B9%E6%9C%AD%E6%A9%9FQR%E3%82%AF%E3%83%AC%E3%82%B8%E3%83%83%E3%83%88%E3%82%BF%E3%83%83%E3%83%81%E9%83%A8%E5%88%86.jpg/1920px-%E9%98%AA%E7%A5%9E%E6%94%B9%E6%9C%AD%E6%A9%9FQR%E3%82%AF%E3%83%AC%E3%82%B8%E3%83%83%E3%83%88%E3%82%BF%E3%83%83%E3%83%81%E9%83%A8%E5%88%86.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Trounce', 'file': 'bc_commons_005.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:4_PAO_12M_2007-07-12.jpg', 'title': 'File:4 PAO 12M 2007-07-12.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a5/4_PAO_12M_2007-07-12.jpg/1920px-4_PAO_12M_2007-07-12.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'U.S. Government', 'file': 'bc_commons_014.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Apn2002_barcode.jpg', 'title': 'File:Apn2002 barcode.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/78/Apn2002_barcode.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'work shown: Austrian Airlines', 'file': 'bc_commons_016.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Austrian_Airways.jpg', 'title': 'File:Austrian Airways.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/ba/Austrian_Airways.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Joeb07', 'file': 'bc_commons_019.jpg', 'kind': 'barcode', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bahnstrecke_Eilenburg_Wurzen_Bf_Zschepa-Hohburg15.jpg', 'title': 'File:Bahnstrecke Eilenburg Wurzen Bf Zschepa-Hohburg15.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/b9/Bahnstrecke_Eilenburg_Wurzen_Bf_Zschepa-Hohburg15.jpg/1920px-Bahnstrecke_Eilenburg_Wurzen_Bf_Zschepa-Hohburg15.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'The original uploader was Hmilch at German Wikipedia.', 'file': 'bc_commons_021.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Barcode_Code39_1234567890.png', 'title': 'File:Barcode Code39 1234567890.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/94/Barcode_Code39_1234567890.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': '装備: 川崎市立図書館スキャン者: Kkairri[話][歴]', 'file': 'bc_commons_023.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Barcode_label_and_character_string_label_on_library_material.jpg', 'title': 'File:Barcode label and character string label on library material.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4d/Barcode_label_and_character_string_label_on_library_material.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Aikzhobi', 'file': 'bc_commons_024.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Barcode_label.jpg', 'title': 'File:Barcode label.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/10/Barcode_label.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Fraxinus2', 'file': 'bc_commons_027.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Book-Code_(Japan).jpg', 'title': 'File:Book-Code (Japan).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/34/Book-Code_%28Japan%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'User:Mateus2019', 'file': 'bc_commons_029.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CZE_%E2%80%94_Receipt_from_National_Gallery_Prague_(Convent_of_St_Agnes_of_Bohemia_%C2%B7_museum_%E2%80%B3Medieval_Art_in_Bohemia_and_Central_Europe_1200%E2%81%A0%E2%80%93%E2%81%A01550%E2%80%B3),_2024_%E2%80%94_Mattes.jpg', 'title': 'File:CZE — Receipt from National Gallery Prague (Convent of St Agnes of Bohemia · museum ″Medieval Art in Bohemia and Central Europe 1200\\u2060–\\u20601550″), 2024 — Mattes.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/3f/CZE_%E2%80%94_Receipt_from_National_Gallery_Prague_%28Convent_of_St_Agnes_of_Bohemia_%C2%B7_museum_%E2%80%B3Medieval_Art_in_Bohemia_and_Central_Europe_1200%E2%81%A0%E2%80%93%E2%81%A01550%E2%80%B3%29%2C_2024_%E2%80%94_Mattes.jpg/1920px-thumbnail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'The original uploader was Romary at French Wikipedia.', 'file': 'bc_commons_032.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Code_barres.png', 'title': 'File:Code barres.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/ba/Code_barres.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'SalomonCeb 15:57, 5 July 2007 (UTC)', 'file': 'bc_commons_033.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Code39.png', 'title': 'File:Code39.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4f/Code39.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'No machine-readable author provided. Echtner assumed (based on copyright claims).', 'file': 'bc_commons_036.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Deutsche_Pharmazentralnummer.jpg', 'title': 'File:Deutsche Pharmazentralnummer.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f9/Deutsche_Pharmazentralnummer.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Ibrahim Barakat', 'file': 'bc_commons_037.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Device1.jpg', 'title': 'File:Device1.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/8b/Device1.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'SchmiAlf', 'file': 'bc_commons_040.jpg', 'kind': 'barcode', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:EAN_auf_einer_Teepackung.jpg', 'title': 'File:EAN auf einer Teepackung.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/EAN_auf_einer_Teepackung.jpg/1920px-EAN_auf_einer_Teepackung.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sokolikmawwer0', 'file': 'bc_commons_041.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:EAN-13_barcode_on_a_gummy_candy_package.jpg', 'title': 'File:EAN-13 barcode on a gummy candy package.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/dd/EAN-13_barcode_on_a_gummy_candy_package.jpg/1920px-EAN-13_barcode_on_a_gummy_candy_package.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Terryburton at English Wikipedia', 'file': 'bc_commons_042.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:EAN-13-ISMN-13.png', 'title': 'File:EAN-13-ISMN-13.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/5/58/EAN-13-ISMN-13.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'GS1', 'file': 'bc_commons_043.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:EAN-8_Strichcode_mit_Groessen.png', 'title': 'File:EAN-8 Strichcode mit Groessen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/9b/EAN-8_Strichcode_mit_Groessen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'REWE', 'file': 'bc_commons_046.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:EAN-Obst.jpg', 'title': 'File:EAN-Obst.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/bb/EAN-Obst.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Vương Ngân Hà at vi.wikipedia', 'file': 'bc_commons_048.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:EAN13.jpg', 'title': 'File:EAN13.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f1/EAN13.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'DontPanic', 'file': 'bc_commons_049.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Ean.png', 'title': 'File:Ean.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/46/Ean.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Alexandre Christoyannopoulos', 'file': 'bc_commons_050.jpg', 'kind': 'barcode', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Essays_in_Anarchism_and_Religion_Volume_01_(page_330_crop).jpg', 'title': 'File:Essays in Anarchism and Religion Volume 01 (page 330 crop).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7f/Essays_in_Anarchism_and_Religion_Volume_01_%28page_330_crop%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'bc_commons_051.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:EverFocus_Electronics_MAC_address_barcode_stickers_20170320.jpg', 'title': 'File:EverFocus Electronics MAC address barcode stickers 20170320.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/13/EverFocus_Electronics_MAC_address_barcode_stickers_20170320.jpg/1920px-EverFocus_Electronics_MAC_address_barcode_stickers_20170320.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Richard Gilbert', 'file': 'bc_commons_062.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Hitmans_barcode.jpg', 'title': 'File:Hitmans barcode.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/b4/Hitmans_barcode.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Ricardothegreatest at English Wikipedia', 'file': 'bc_commons_063.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Hitmans_barcode2.jpg', 'title': 'File:Hitmans barcode2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7e/Hitmans_barcode2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Johanwiden', 'file': 'bc_commons_066.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:How_to_scan_part_of_an_EAN-13_barcode.png', 'title': 'File:How to scan part of an EAN-13 barcode.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/99/How_to_scan_part_of_an_EAN-13_barcode.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'RatulAsian', 'file': 'bc_commons_076.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:ISBN_Barcode_for_978-984-34-9530-3.jpg', 'title': 'File:ISBN Barcode for 978-984-34-9530-3.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/fa/ISBN_Barcode_for_978-984-34-9530-3.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': '', 'file': 'bc_commons_077.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:ISBN.JPG', 'title': 'File:ISBN.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/d2/ISBN.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Terryburton at English Wikipedia', 'file': 'bc_commons_081.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Isbn_add5.png', 'title': 'File:Isbn add5.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/94/Isbn_add5.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Jorgebarrios', 'file': 'bc_commons_083.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Juegos_Diana.jpg', 'title': 'File:Juegos Diana.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/12/Juegos_Diana.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'kulupu pi lipu tenpo', 'file': 'bc_commons_094.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Lipu_tenpo_-_ISSN.png', 'title': 'File:Lipu tenpo - ISSN.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/bb/Lipu_tenpo_-_ISSN.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Lufthansa', 'file': 'bc_commons_097.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Lufthansa_baggage_identification_tag.jpg', 'title': 'File:Lufthansa baggage identification tag.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/94/Lufthansa_baggage_identification_tag.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Miaowen', 'file': 'bc_commons_103.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Miaowen.png', 'title': 'File:Miaowen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e2/Miaowen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'RomekZylla', 'file': 'bc_commons_118.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:R-ZPO-2011.JPG', 'title': 'File:R-ZPO-2011.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/94/R-ZPO-2011.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Ibrahim Barakat', 'file': 'bc_commons_119.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Reading_or_oblique_proximal_or_distal.jpg', 'title': 'File:Reading or oblique proximal or distal.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/22/Reading_or_oblique_proximal_or_distal.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Kozuch', 'file': 'bc_commons_126.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:RouterBoard_133_back_with_miniPCI_card_slot.jpg', 'title': 'File:RouterBoard 133 back with miniPCI card slot.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/25/RouterBoard_133_back_with_miniPCI_card_slot.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Nieuw at Dutch Wikipedia', 'file': 'bc_commons_135.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Streepjescode.JPG', 'title': 'File:Streepjescode.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f3/Streepjescode.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'PunxPressCZ', 'file': 'bc_commons_137.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Symbol_%E2%84%AE_02.jpg', 'title': 'File:Symbol ℮ 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a0/Symbol_%E2%84%AE_02.jpg/1920px-Symbol_%E2%84%AE_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'PunxPressCZ', 'file': 'bc_commons_138.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Symbol_%E2%84%AE_03.jpg', 'title': 'File:Symbol ℮ 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fa/Symbol_%E2%84%AE_03.jpg/1920px-Symbol_%E2%84%AE_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Rick Stambaugh', 'file': 'bc_commons_143.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:USA_meter_stamp_TST-PO-B6.1(1)_tracking_barcode.jpeg', 'title': 'File:USA meter stamp TST-PO-B6.1(1) tracking barcode.jpeg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/61/USA_meter_stamp_TST-PO-B6.1%281%29_tracking_barcode.jpeg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Rick Stambaugh', 'file': 'bc_commons_144.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:USA_meter_stamp_TST-PO-B6.4_tracking_barcode.jpg', 'title': 'File:USA meter stamp TST-PO-B6.4 tracking barcode.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/99/USA_meter_stamp_TST-PO-B6.4_tracking_barcode.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Wagtail11', 'file': 'bc_commons_151.jpg', 'kind': 'barcode', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Waglabel_Free_Barcode_Software.png', 'title': 'File:Waglabel Free Barcode Software.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/01/Waglabel_Free_Barcode_Software.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Thomas Schmidt (NetAction)', 'file': 'bc_commons_153.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Wikipedia-Buch-Rueckseite-Barcode-OhneBall.jpg', 'title': 'File:Wikipedia-Buch-Rueckseite-Barcode-OhneBall.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/63/Wikipedia-Buch-Rueckseite-Barcode-OhneBall.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Mark Mrwizard', 'file': 'bc_commons_156.jpg', 'kind': 'barcode', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:%E6%9C%A8%E7%B6%BF_%E9%81%BA%E4%BC%9D%E5%AD%90%E7%B5%84%E6%8F%9B%E5%A4%A7%E8%B1%86%E4%B8%8D%E4%BD%BF%E7%94%A8_%E6%B6%88%E6%B3%A1%E5%89%A4%E4%B8%8D%E4%BD%BF%E7%94%A8_(14129275244).jpg', 'title': 'File:木綿 遺伝子組換大豆不使用 消泡剤不使用 (14129275244).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c7/%E6%9C%A8%E7%B6%BF_%E9%81%BA%E4%BC%9D%E5%AD%90%E7%B5%84%E6%8F%9B%E5%A4%A7%E8%B1%86%E4%B8%8D%E4%BD%BF%E7%94%A8_%E6%B6%88%E6%B3%A1%E5%89%A4%E4%B8%8D%E4%BD%BF%E7%94%A8_%2814129275244%29.jpg/1920px-%E6%9C%A8%E7%B6%BF_%E9%81%BA%E4%BC%9D%E5%AD%90%E7%B5%84%E6%8F%9B%E5%A4%A7%E8%B1%86%E4%B8%8D%E4%BD%BF%E7%94%A8_%E6%B6%88%E6%B3%A1%E5%89%A4%E4%B8%8D%E4%BD%BF%E7%94%A8_%2814129275244%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_003.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Annie_Liu%27s_business_card,_Atech_Peripherals_20250810.jpg', 'title': "File:Annie Liu's business card, Atech Peripherals 20250810.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/39/Annie_Liu%27s_business_card%2C_Atech_Peripherals_20250810.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_015.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Chang_Yuan_Motor_Taipei_Branch_business_card_20210809.jpg', 'title': 'File:Chang Yuan Motor Taipei Branch business card 20210809.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/17/Chang_Yuan_Motor_Taipei_Branch_business_card_20210809.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'US DOJ', 'file': 'commons_021.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:DOJ_IER_QR_Code.jpg', 'title': 'File:DOJ IER QR Code.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/06/DOJ_IER_QR_Code.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Krzysztof Popławski', 'file': 'commons_066.jpg', 'kind': 'barcode', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club,_Kazimierz_Dolny,_June_2025,_SOULinPIX_087.jpg', 'title': 'File:Historic Jatki and Trzeci Ksiezyc Dwa Brzegi festival club, Kazimierz Dolny, June 2025, SOULinPIX 087.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/af/Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club%2C_Kazimierz_Dolny%2C_June_2025%2C_SOULinPIX_087.jpg/1920px-Historic_Jatki_and_Trzeci_Ksiezyc_Dwa_Brzegi_festival_club%2C_Kazimierz_Dolny%2C_June_2025%2C_SOULinPIX_087.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jürgen Howaldt', 'file': 'commons_069.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 3.0 de', 'source': 'https://commons.wikimedia.org/wiki/File:Infotafel_-_Forum_am_Wall_(Lage).jpg', 'title': 'File:Infotafel - Forum am Wall (Lage).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/63/Infotafel_-_Forum_am_Wall_%28Lage%29.jpg/1920px-Infotafel_-_Forum_am_Wall_%28Lage%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_082.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Koopgoot_festivals_greenscreen_with_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2021)_02.jpg', 'title': 'File:Koopgoot festivals greenscreen with QR Code, Rotterdam-Centrum, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c2/Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_02.jpg/1920px-Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Retired electrician', 'file': 'commons_096.jpg', 'kind': 'barcode', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Moscow,_%27Assaulting_fare_officers_is_a_crime%27,_Dec_2025_03.jpg', 'title': "File:Moscow, 'Assaulting fare officers is a crime', Dec 2025 03.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/6b/Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03.jpg/1920px-Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tony Webster from Minneapolis, Minnesota, United States', 'file': 'commons_097.jpg', 'kind': 'barcode', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve,_Minnesota_(28519465928).jpg', 'title': 'File:Munzee Scavenger Hunt Game QR Code Sticker - Spring Lake Park Reserve, Minnesota (28519465928).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve%2C_Minnesota_%2828519465928%29.jpg/1920px-Munzee_Scavenger_Hunt_Game_QR_Code_Sticker_-_Spring_Lake_Park_Reserve%2C_Minnesota_%2828519465928%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Aisano', 'file': 'commons_098.jpg', 'kind': 'barcode', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:M%C3%A1te_to_v_kapse.jpeg', 'title': 'File:Máte to v kapse.jpeg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/82/M%C3%A1te_to_v_kapse.jpeg/1920px-M%C3%A1te_to_v_kapse.jpeg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Oceantownshipaction', 'file': 'commons_101.jpg', 'kind': 'barcode', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Ocean_Township_Action_QR_Code_Flyer.jpg', 'title': 'File:Ocean Township Action QR Code Flyer.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/13/Ocean_Township_Action_QR_Code_Flyer.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sonixrulerz', 'file': 'commons_103.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Payment_Terminals_Used_By_NETS_SG.png', 'title': 'File:Payment Terminals Used By NETS SG.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e6/Payment_Terminals_Used_By_NETS_SG.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_104.jpg', 'kind': 'barcode', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Pizza_Hut_pizza_box_sticker_20220110.jpg', 'title': 'File:Pizza Hut pizza box sticker 20220110.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/b6/Pizza_Hut_pizza_box_sticker_20220110.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Ministry of Health, Labour and Welfare', 'file': 'commons_105.jpg', 'kind': 'barcode', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Poster_of_Contact_Confirming_Application_COCOA.jpg', 'title': 'File:Poster of Contact Confirming Application COCOA.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/ac/Poster_of_Contact_Confirming_Application_COCOA.jpg/1920px-Poster_of_Contact_Confirming_Application_COCOA.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'SCJiang', 'file': 'commons_000.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_(Fuzhou_Metro).jpg', 'title': 'File:20171118 ticket by QR code payment AD at Fuzhou Railway Station (Fuzhou Metro).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cd/20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_%28Fuzhou_Metro%29.jpg/1920px-20171118_ticket_by_QR_code_payment_AD_at_Fuzhou_Railway_Station_%28Fuzhou_Metro%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Achim Hepp from Dortmund, Germany', 'file': 'commons_001.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:808s_%26_Heartbreak_Snap%26Send_2009.jpg', 'title': 'File:808s & Heartbreak Snap&Send 2009.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/6f/808s_%26_Heartbreak_Snap%26Send_2009.jpg/1920px-808s_%26_Heartbreak_Snap%26Send_2009.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Black~commonswiki', 'file': 'commons_002.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:ANA4938_e-ticket_to_Fukuoka_20080417.jpg', 'title': 'File:ANA4938 e-ticket to Fukuoka 20080417.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/95/ANA4938_e-ticket_to_Fukuoka_20080417.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Shwangtianyuan', 'file': 'commons_004.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Art_wall_at_Pinglonglu_West_station-20260216.jpg', 'title': 'File:Art wall at Pinglonglu West station-20260216.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5e/Art_wall_at_Pinglonglu_West_station-20260216.jpg/1920px-Art_wall_at_Pinglonglu_West_station-20260216.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'McGov1258', 'file': 'commons_005.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg', 'title': 'File:Automatic Systems SlimLane EPR Optical Turnstile swing glass with QR reader and Elev Dest Dispatch.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/bb/Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg/1920px-Automatic_Systems_SlimLane_EPR_Optical_Turnstile_swing_glass_with_QR_reader_and_Elev_Dest_Dispatch.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_006.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg', 'title': 'File:Bahamut Anime Crazy promotion video wall 20160211.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fe/Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg/1920px-Bahamut_Anime_Crazy_promotion_video_wall_20160211.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Snoopy1964', 'file': 'commons_007.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bluescreen_Windows_10.jpg', 'title': 'File:Bluescreen Windows 10.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/13/Bluescreen_Windows_10.jpg/1920px-Bluescreen_Windows_10.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_008.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Bonnet_MET_1989.88_TQR.jpg', 'title': 'File:Bonnet MET 1989.88 TQR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c5/Bonnet_MET_1989.88_TQR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TankFighter88', 'file': 'commons_009.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Bus_yape_QR_payment.jpg', 'title': 'File:Bus yape QR payment.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ae/Bus_yape_QR_payment.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_010.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CWT65_ticket_6215583843452929.jpg', 'title': 'File:CWT65 ticket 6215583843452929.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/01/CWT65_ticket_6215583843452929.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Captainmorlypogi1959', 'file': 'commons_011.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg', 'title': 'File:Cabanatuan City QR Code Contact Tracing Poster against COVID19.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1d/Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg/1920px-Cabanatuan_City_QR_Code_Contact_Tracing_Poster_against_COVID19.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_012.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg', 'title': 'File:Card and QR Code reader on a Higer KLQ6106GAEV bus in Suzhou-20260329.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d4/Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg/1920px-Card_and_QR_Code_reader_on_a_Higer_KLQ6106GAEV_bus_in_Suzhou-20260329.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_013.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg', 'title': 'File:Card and QR Code reader on a Yutong E10 in Shanghai-20260214.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ed/Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg/1920px-Card_and_QR_Code_reader_on_a_Yutong_E10_in_Shanghai-20260214.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': "Katie Crampton (Images and Logo), Amy O'Riordan (Text and information)", 'file': 'commons_014.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Celtic_Knot_Conference_Poster_Open_Call_with_QR_code_(Irish_Version).jpg', 'title': 'File:Celtic Knot Conference Poster Open Call with QR code (Irish Version).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7b/Celtic_Knot_Conference_Poster_Open_Call_with_QR_code_%28Irish_Version%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Michał Beim', 'file': 'commons_016.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Chinese_road_sign_with_QR_code_(Hainan_2025).jpg', 'title': 'File:Chinese road sign with QR code (Hainan 2025).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/b/b1/Chinese_road_sign_with_QR_code_%28Hainan_2025%29.jpg/1920px-Chinese_road_sign_with_QR_code_%28Hainan_2025%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_017.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Citibank_Taiwan_business_card_20190729.jpg', 'title': 'File:Citibank Taiwan business card 20190729.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e8/Citibank_Taiwan_business_card_20190729.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_018.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CloBA_business_card_20230513.jpg', 'title': 'File:CloBA business card 20230513.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4f/CloBA_business_card_20230513.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_019.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:CloBA_business_card_20250816.jpg', 'title': 'File:CloBA business card 20250816.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/36/CloBA_business_card_20250816.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Microsoft Corporation', 'file': 'commons_020.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:CrowdStrike_blue_screen_of_death.png', 'title': 'File:CrowdStrike blue screen of death.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/b6/CrowdStrike_blue_screen_of_death.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'David Shankbone', 'file': 'commons_022.jpg', 'kind': 'text', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG', 'title': 'File:Day 21 Occupy Wall Street October 6 2011 Shankbone 8.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5a/Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG/1920px-Day_21_Occupy_Wall_Street_October_6_2011_Shankbone_8.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_023.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:De_Huurverhoging_QR_code,_Utrecht_(2023).jpg', 'title': 'File:De Huurverhoging QR code, Utrecht (2023).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a6/De_Huurverhoging_QR_code%2C_Utrecht_%282023%29.jpg/1920px-De_Huurverhoging_QR_code%2C_Utrecht_%282023%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Mallikarjunasj', 'file': 'commons_024.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg', 'title': 'File:Digital Payments initiative -QR Code Scanning by BMTC Bengaluru in Corona Times 2020.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/90/Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg/1920px-Digital_Payments_initiative_-QR_Code_Scanning_by_BMTC_Bengaluru_in_Corona_Times_2020.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Shwangtianyuan', 'file': 'commons_025.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg', 'title': 'File:E-CNY Payment QR Code at C-Store Fangzhong Street.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/df/E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg/1920px-E-CNY_Payment_QR_Code_at_C-Store_Fangzhong_Street.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Pseudonym1409', 'file': 'commons_026.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:EPC-QR-Code_f%C3%BCr_eine_SEPA-%C3%9Cberweisung_erstellen.png', 'title': 'File:EPC-QR-Code für eine SEPA-Überweisung erstellen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/71/EPC-QR-Code_f%C3%BCr_eine_SEPA-%C3%9Cberweisung_erstellen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Pseudonym1409', 'file': 'commons_027.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Ein_EPC-QR-Code_ist_ein_QR-Code_f%C3%BCr_eine_%C3%9Cberweisung_im_SEPA-Zahlungsverkehr.png', 'title': 'File:Ein EPC-QR-Code ist ein QR-Code für eine Überweisung im SEPA-Zahlungsverkehr.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c7/Ein_EPC-QR-Code_ist_ein_QR-Code_f%C3%BCr_eine_%C3%9Cberweisung_im_SEPA-Zahlungsverkehr.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_028.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euromast_Standard_Entry_Ticket_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_01.jpg', 'title': 'File:Euromast Standard Entry Ticket QR Code, Rotterdam-Centrum, Rotterdam (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/39/Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg/1920px-Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_029.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euromast_Standard_Entry_Ticket_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_02.jpg', 'title': 'File:Euromast Standard Entry Ticket QR Code, Rotterdam-Centrum, Rotterdam (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/96/Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg/1920px-Euromast_Standard_Entry_Ticket_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_030.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euroscoop_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_01.jpg', 'title': 'File:Euroscoop QR Code, Rotterdam-Centrum, Rotterdam (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg/1920px-Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_031.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Euroscoop_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2023)_02.jpg', 'title': 'File:Euroscoop QR Code, Rotterdam-Centrum, Rotterdam (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d8/Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg/1920px-Euroscoop_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_032.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:FET_Taipei_Information_Park_Store_business_card_20200223.jpg', 'title': 'File:FET Taipei Information Park Store business card 20200223.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/93/FET_Taipei_Information_Park_Store_business_card_20200223.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_033.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg', 'title': 'File:Facebook QR code of Proware Multimedia official fansite on the wall 20230127.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/7b/Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg/1920px-Facebook_QR_code_of_Proware_Multimedia_official_fansite_on_the_wall_20230127.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_034.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Fantasy_Factory_business_card_20230225.jpg', 'title': 'File:Fantasy Factory business card 20230225.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/92/Fantasy_Factory_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_035.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg', 'title': "File:Flora Cheng's handbag and business card box 20220716.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/2e/Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg/1920px-Flora_Cheng%27s_handbag_and_business_card_box_20220716.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Pk.over', 'file': 'commons_036.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:FutaBus_POS_QR_code_payment_screen_for_bus_tickets.jpg', 'title': 'File:FutaBus POS QR code payment screen for bus tickets.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/21/FutaBus_POS_QR_code_payment_screen_for_bus_tickets.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Conty', 'file': 'commons_037.jpg', 'kind': 'text', 'license': 'CC BY 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Gerobatrachus_with_prey_TQR_500.JPG', 'title': 'File:Gerobatrachus with prey TQR 500.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/37/Gerobatrachus_with_prey_TQR_500.JPG/1920px-Gerobatrachus_with_prey_TQR_500.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'LUIAHM GEEAH', 'file': 'commons_038.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg', 'title': 'File:HK Sheung Wan Post Office machine vending computer printed postal stamps QR code March 2021 SS2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/11/HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg/1920px-HK_Sheung_Wan_Post_Office_machine_vending_computer_printed_postal_stamps_QR_code_March_2021_SS2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'HAOMena LAOUCIE', 'file': 'commons_039.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_01.jpg', 'title': 'File:HK TKO 將軍澳南 Tseung Kwan O South 唐俊街 21 Tong Chun Street 海翩滙 Papillons Square shop 海港酒家 Victoria Harbour Seafood Restaurant menu n paper document QR code October 2021 SS2 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/73/HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_01.jpg/1920px-thumbnail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'HAOMena LAOUCIE', 'file': 'commons_040.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_02.jpg', 'title': 'File:HK TKO 將軍澳南 Tseung Kwan O South 唐俊街 21 Tong Chun Street 海翩滙 Papillons Square shop 海港酒家 Victoria Harbour Seafood Restaurant menu n paper document QR code October 2021 SS2 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f4/HK_TKO_%E5%B0%87%E8%BB%8D%E6%BE%B3%E5%8D%97_Tseung_Kwan_O_South_%E5%94%90%E4%BF%8A%E8%A1%97_21_Tong_Chun_Street_%E6%B5%B7%E7%BF%A9%E6%BB%99_Papillons_Square_shop_%E6%B5%B7%E6%B8%AF%E9%85%92%E5%AE%B6_Victoria_Harbour_Seafood_Restaurant_menu_n_paper_document_QR_code_October_2021_SS2_02.jpg/1920px-thumbnail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'SEEA Wangim 882', 'file': 'commons_041.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg', 'title': 'File:HK WC Wan Chai MTR Station art wall artworks This is Wan Chai by Jevan Chowdhury 葉萬 喬杜里 QR code November 2021 SS2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg/1920px-HK_WC_Wan_Chai_MTR_Station_art_wall_artworks_This_is_Wan_Chai_by_Jevan_Chowdhury_%E8%91%89%E8%90%AC_%E5%96%AC%E6%9D%9C%E9%87%8C_QR_code_November_2021_SS2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Auyang Dingyatameo', 'file': 'commons_042.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg', 'title': 'File:HK WC 灣仔 Wan Chai 香港演藝學院 HKAPA Campus 開放日 Open Day March 2019 IX2 QR Code Poster sign.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/15/HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg/1920px-HK_WC_%E7%81%A3%E4%BB%94_Wan_Chai_%E9%A6%99%E6%B8%AF%E6%BC%94%E8%97%9D%E5%AD%B8%E9%99%A2_HKAPA_Campus_%E9%96%8B%E6%94%BE%E6%97%A5_Open_Day_March_2019_IX2_QR_Code_Poster_sign.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'SUZHBSCOA', 'file': 'commons_043.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg', 'title': 'File:HK 海洋公園 Ocean Park ticket counter QR Code OEM Cool fans April 2017 IX1.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ef/HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg/1920px-HK_%E6%B5%B7%E6%B4%8B%E5%85%AC%E5%9C%92_Ocean_Park_ticket_counter_QR_Code_OEM_Cool_fans_April_2017_IX1.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_044.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/26/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_045.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d8/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'CWMBOA WLAIMEU 336', 'file': 'commons_046.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg', 'title': 'File:HK 金鐘港鐵站 Admiralty MTR Station big QR Code wall April 2021 SS2 06.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/80/HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg/1920px-HK_%E9%87%91%E9%90%98%E6%B8%AF%E9%90%B5%E7%AB%99_Admiralty_MTR_Station_big_QR_Code_wall_April_2021_SS2_06.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Hawoamz WLA', 'file': 'commons_047.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg', 'title': 'File:HK 金鐘站 Admiralty MTR Station interior stairs big QR Code May 2019 IX2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c8/HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg/1920px-HK_%E9%87%91%E9%90%98%E7%AB%99_Admiralty_MTR_Station_interior_stairs_big_QR_Code_May_2019_IX2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Btcprox', 'file': 'commons_048.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Hand_sanitiser_vending_machine,_2021-04-29.jpg', 'title': 'File:Hand sanitiser vending machine, 2021-04-29.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d5/Hand_sanitiser_vending_machine%2C_2021-04-29.jpg/1920px-Hand_sanitiser_vending_machine%2C_2021-04-29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Uriel Peled', 'file': 'commons_049.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Happy_valentines_Visual_QR_Code_poster.jpg', 'title': 'File:Happy valentines Visual QR Code poster.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c2/Happy_valentines_Visual_QR_Code_poster.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_050.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Llys_Owain,_Llanfairfechan_-_geograph.org.uk_-_6299718.jpg', 'title': 'File:HiPoints information QR code at Llys Owain, Llanfairfechan - geograph.org.uk - 6299718.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/38/HiPoints_information_QR_code_at_Llys_Owain%2C_Llanfairfechan_-_geograph.org.uk_-_6299718.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_051.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Penrhyn_Hall,_Bangor_-_geograph.org.uk_-_7738503.jpg', 'title': 'File:HiPoints information QR code at Penrhyn Hall, Bangor - geograph.org.uk - 7738503.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/dd/HiPoints_information_QR_code_at_Penrhyn_Hall%2C_Bangor_-_geograph.org.uk_-_7738503.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_052.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_Plas_Mawr,_Conwy_-_geograph.org.uk_-_6461751.jpg', 'title': 'File:HiPoints information QR code at Plas Mawr, Conwy - geograph.org.uk - 6461751.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/1d/HiPoints_information_QR_code_at_Plas_Mawr%2C_Conwy_-_geograph.org.uk_-_6461751.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_053.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_The_Heath,_Llanfairfechan_-_geograph.org.uk_-_6302813.jpg', 'title': 'File:HiPoints information QR code at The Heath, Llanfairfechan - geograph.org.uk - 6302813.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/5/5d/HiPoints_information_QR_code_at_The_Heath%2C_Llanfairfechan_-_geograph.org.uk_-_6302813.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_054.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_The_Llangollen,_Bethesda_-_geograph.org.uk_-_6176776.jpg', 'title': 'File:HiPoints information QR code at The Llangollen, Bethesda - geograph.org.uk - 6176776.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f3/HiPoints_information_QR_code_at_The_Llangollen%2C_Bethesda_-_geograph.org.uk_-_6176776.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_055.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_railway_station,_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg', 'title': 'File:HiPoints information QR code at railway station, Penmaenmawr - geograph.org.uk - 3043922.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/dc/HiPoints_information_QR_code_at_railway_station%2C_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg/1920px-HiPoints_information_QR_code_at_railway_station%2C_Penmaenmawr_-_geograph.org.uk_-_3043922.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_056.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_Drill_Hall,_Llandudno_-_geograph.org.uk_-_6579612.jpg', 'title': 'File:HiPoints information QR code at the Drill Hall, Llandudno - geograph.org.uk - 6579612.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/47/HiPoints_information_QR_code_at_the_Drill_Hall%2C_Llandudno_-_geograph.org.uk_-_6579612.jpg/1920px-HiPoints_information_QR_code_at_the_Drill_Hall%2C_Llandudno_-_geograph.org.uk_-_6579612.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_057.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_Panton_Arms,_Pentraeth_-_geograph.org.uk_-_7562892.jpg', 'title': 'File:HiPoints information QR code at the Panton Arms, Pentraeth - geograph.org.uk - 7562892.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/1/1a/HiPoints_information_QR_code_at_the_Panton_Arms%2C_Pentraeth_-_geograph.org.uk_-_7562892.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_058.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_cenotaph,_Bethesda_-_geograph.org.uk_-_6165275.jpg', 'title': 'File:HiPoints information QR code at the cenotaph, Bethesda - geograph.org.uk - 6165275.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/8b/HiPoints_information_QR_code_at_the_cenotaph%2C_Bethesda_-_geograph.org.uk_-_6165275.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_059.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_war_memorial,_Dwygyfylchi_-_geograph.org.uk_-_7938837.jpg', 'title': 'File:HiPoints information QR code at the war memorial, Dwygyfylchi - geograph.org.uk - 7938837.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/c1/HiPoints_information_QR_code_at_the_war_memorial%2C_Dwygyfylchi_-_geograph.org.uk_-_7938837.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_060.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_at_the_war_memorial,_Llanfairfechan_-_geograph.org.uk_-_6265621.jpg', 'title': 'File:HiPoints information QR code at the war memorial, Llanfairfechan - geograph.org.uk - 6265621.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/ba/HiPoints_information_QR_code_at_the_war_memorial%2C_Llanfairfechan_-_geograph.org.uk_-_6265621.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_061.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_for_the_Church_Institute,_Llanfairfechan_-_geograph.org.uk_-_6238154.jpg', 'title': 'File:HiPoints information QR code for the Church Institute, Llanfairfechan - geograph.org.uk - 6238154.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e8/HiPoints_information_QR_code_for_the_Church_Institute%2C_Llanfairfechan_-_geograph.org.uk_-_6238154.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Meirion', 'file': 'commons_062.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_for_the_old_school,_Llanrhos_-_geograph.org.uk_-_6540288.jpg', 'title': 'File:HiPoints information QR code for the old school, Llanrhos - geograph.org.uk - 6540288.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5b/HiPoints_information_QR_code_for_the_old_school%2C_Llanrhos_-_geograph.org.uk_-_6540288.jpg/1920px-HiPoints_information_QR_code_for_the_old_school%2C_Llanrhos_-_geograph.org.uk_-_6540288.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_063.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_Lower_Gate_Street,_Conwy_-_geograph.org.uk_-_3126912.jpg', 'title': 'File:HiPoints information QR code on Lower Gate Street, Conwy - geograph.org.uk - 3126912.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/49/HiPoints_information_QR_code_on_Lower_Gate_Street%2C_Conwy_-_geograph.org.uk_-_3126912.jpg/1920px-HiPoints_information_QR_code_on_Lower_Gate_Street%2C_Conwy_-_geograph.org.uk_-_3126912.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_064.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_sea_wall,_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg', 'title': 'File:HiPoints information QR code on sea wall, Penrhyn Bay - geograph.org.uk - 2984830.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/4b/HiPoints_information_QR_code_on_sea_wall%2C_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg/1920px-HiPoints_information_QR_code_on_sea_wall%2C_Penrhyn_Bay_-_geograph.org.uk_-_2984830.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Meirion', 'file': 'commons_065.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:HiPoints_information_QR_code_on_the_Promenade,_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg', 'title': 'File:HiPoints information QR code on the Promenade, Penmaenmawr - geograph.org.uk - 3054754.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f9/HiPoints_information_QR_code_on_the_Promenade%2C_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg/1920px-HiPoints_information_QR_code_on_the_Promenade%2C_Penmaenmawr_-_geograph.org.uk_-_3054754.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'OathOn', 'file': 'commons_067.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park,_Chatham,_Kent,_England_-_4_October_2025.jpg', 'title': 'File:Hozah automatic parking payment sign with QR code on Pentagon Shopping Centre roof car park, Chatham, Kent, England - 4 October 2025.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/73/Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park%2C_Chatham%2C_Kent%2C_England_-_4_October_2025.jpg/1920px-Hozah_automatic_parking_payment_sign_with_QR_code_on_Pentagon_Shopping_Centre_roof_car_park%2C_Chatham%2C_Kent%2C_England_-_4_October_2025.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Syced', 'file': 'commons_068.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Huge_QR_code_billboard_in_central_Shibuya,_readable_even_behind_trees.jpg', 'title': 'File:Huge QR code billboard in central Shibuya, readable even behind trees.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/3d/Huge_QR_code_billboard_in_central_Shibuya%2C_readable_even_behind_trees.jpg/1920px-Huge_QR_code_billboard_in_central_Shibuya%2C_readable_even_behind_trees.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jürgen Howaldt', 'file': 'commons_070.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0 de', 'source': 'https://commons.wikimedia.org/wiki/File:Infotafel_-_Gesch%C3%A4ftshaus_-_Am_Wall_175-177_QR.jpg', 'title': 'File:Infotafel - Geschäftshaus - Am Wall 175-177 QR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/c/cb/Infotafel_-_Gesch%C3%A4ftshaus_-_Am_Wall_175-177_QR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sonixrulerz', 'file': 'commons_071.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg', 'title': 'File:Ingenico Desk 5000 Payment Screen NETS SG.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg/1920px-Ingenico_Desk_5000_Payment_Screen_NETS_SG.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sonixrulerz', 'file': 'commons_072.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_ICT250_Menu_Screen_NETS_SG.jpg', 'title': 'File:Ingenico ICT250 Menu Screen NETS SG.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/6/65/Ingenico_ICT250_Menu_Screen_NETS_SG.jpg/1920px-Ingenico_ICT250_Menu_Screen_NETS_SG.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Sonixrulerz', 'file': 'commons_073.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_ISC250_Payment_NETS_QR.jpg', 'title': 'File:Ingenico ISC250 Payment NETS QR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c0/Ingenico_ISC250_Payment_NETS_QR.jpg/1920px-Ingenico_ISC250_Payment_NETS_QR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'VulcanSphere', 'file': 'commons_074.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_(2026-04-05).jpg', 'title': 'File:Ingenico Move 2500 payment terminal showing QRIS QR code for payment (2026-04-05).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_%282026-04-05%29.jpg/1920px-Ingenico_Move_2500_payment_terminal_showing_QRIS_QR_code_for_payment_%282026-04-05%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'The Japan Racing Association', 'file': 'commons_075.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:JRA_Fukushima_QR_betting_ticket_20110925.jpg', 'title': 'File:JRA Fukushima QR betting ticket 20110925.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/d6/JRA_Fukushima_QR_betting_ticket_20110925.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Nicolas1981', 'file': 'commons_076.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Japan-qr-code-billboard.jpg', 'title': 'File:Japan-qr-code-billboard.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/32/Japan-qr-code-billboard.jpg/1920px-Japan-qr-code-billboard.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Alexis Rondeau from L.E.S., USA', 'file': 'commons_077.jpg', 'kind': 'text', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Japanese_poster_with_QR_codes.jpg', 'title': 'File:Japanese poster with QR codes.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/81/Japanese_poster_with_QR_codes.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_078.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kadorin_Hitomi%27s_business_card_20230225.jpg', 'title': "File:Kadorin Hitomi's business card 20230225.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/70/Kadorin_Hitomi%27s_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_079.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kamoto_Nyugyou_business_card_20230225.jpg', 'title': 'File:Kamoto Nyugyou business card 20230225.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e2/Kamoto_Nyugyou_business_card_20230225.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_080.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Kitamura%27s_business_card_20241012.jpg', 'title': "File:Kitamura's business card 20241012.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/ed/Kitamura%27s_business_card_20241012.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_081.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Koopgoot_festivals_greenscreen_with_QR_Code,_Rotterdam-Centrum,_Rotterdam_(2021)_01.jpg', 'title': 'File:Koopgoot festivals greenscreen with QR Code, Rotterdam-Centrum, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cb/Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_01.jpg/1920px-Koopgoot_festivals_greenscreen_with_QR_Code%2C_Rotterdam-Centrum%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Zoomvisual', 'file': 'commons_083.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:LED_Display_Boards_-_LED_Display_Screens_%26_Video_Wall,_Digital_Touch_Screen_Singapore.jpg', 'title': 'File:LED Display Boards - LED Display Screens & Video Wall, Digital Touch Screen Singapore.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/3c/LED_Display_Boards_-_LED_Display_Screens_%26_Video_Wall%2C_Digital_Touch_Screen_Singapore.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Solomon203', 'file': 'commons_084.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Lien_Cheng_Saxophone_chairperson%27s_business_card_20250810.jpg', 'title': "File:Lien Cheng Saxophone chairperson's business card 20250810.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/2/29/Lien_Cheng_Saxophone_chairperson%27s_business_card_20250810.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Chenspec', 'file': 'commons_085.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel,_April_2024_02.jpg', 'title': 'File:Logo of the Ministry of Agriculture on food products in Israel, April 2024 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/25/Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_02.jpg/1920px-Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_086.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel,_April_2024_03.jpg', 'title': 'File:Logo of the Ministry of Agriculture on food products in Israel, April 2024 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_03.jpg/1920px-Logo_of_the_Ministry_of_Agriculture_on_food_products_in_Israel%2C_April_2024_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Centers for Disease Control and Prevention', 'file': 'commons_087.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:MERS_health_advisory_poster.png', 'title': 'File:MERS health advisory poster.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/32/MERS_health_advisory_poster.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': '', 'file': 'commons_088.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Mantle_MET_CI50.36_TQR.jpg', 'title': 'File:Mantle MET CI50.36 TQR.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/ff/Mantle_MET_CI50.36_TQR.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'RG72', 'file': 'commons_089.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Memortabulo_sur_domo_N_36_en_strato_Respubliko_(Tjumeno).jpg', 'title': 'File:Memortabulo sur domo N 36 en strato Respubliko (Tjumeno).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/cf/Memortabulo_sur_domo_N_36_en_strato_Respubliko_%28Tjumeno%29.jpg/1920px-Memortabulo_sur_domo_N_36_en_strato_Respubliko_%28Tjumeno%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_090.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg', 'title': "File:MengYang's business card at Expo Dome court yard 20260530.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/29/MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg/1920px-MengYang%27s_business_card_at_Expo_Dome_court_yard_20260530.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_091.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Menu_American_Coffee_QR_Codes,_The_Hague_(2023)_01.jpg', 'title': 'File:Menu American Coffee QR Codes, The Hague (2023) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/d/d0/Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_01.jpg/1920px-Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_092.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Menu_American_Coffee_QR_Codes,_The_Hague_(2023)_02.jpg', 'title': 'File:Menu American Coffee QR Codes, The Hague (2023) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/85/Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_02.jpg/1920px-Menu_American_Coffee_QR_Codes%2C_The_Hague_%282023%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_093.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:Mizohyu.JPG', 'title': 'File:Mizohyu.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a9/Mizohyu.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Elliott Brown from Birmingham, United Kingdom', 'file': 'commons_094.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:Monmouth_Museum_-_Priory_Street,_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_(19129243896).jpg', 'title': 'File:Monmouth Museum - Priory Street, Monmouth - Monmouthpedia - Wikipedia QR Code (19129243896).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/Monmouth_Museum_-_Priory_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_%2819129243896%29.jpg/1920px-Monmouth_Museum_-_Priory_Street%2C_Monmouth_-_Monmouthpedia_-_Wikipedia_QR_Code_%2819129243896%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Retired electrician', 'file': 'commons_095.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Moscow,_%27Assaulting_fare_officers_is_a_crime%27,_Dec_2025_03_crop.jpg', 'title': "File:Moscow, 'Assaulting fare officers is a crime', Dec 2025 03 crop.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/01/Moscow%2C_%27Assaulting_fare_officers_is_a_crime%27%2C_Dec_2025_03_crop.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Crookesmoor', 'file': 'commons_099.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:NHS_COVID-19_QR_code_poster.jpg', 'title': 'File:NHS COVID-19 QR code poster.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/7/7b/NHS_COVID-19_QR_code_poster.jpg/1920px-NHS_COVID-19_QR_code_poster.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_100.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Nuria_Train_Ticket_2021.jpg', 'title': 'File:Nuria Train Ticket 2021.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/fc/Nuria_Train_Ticket_2021.jpg/1920px-Nuria_Train_Ticket_2021.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Painjet', 'file': 'commons_102.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_(1).jpg', 'title': 'File:Passengers exit or enter Wuhan Metro system by QR code (1).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c8/Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_%281%29.jpg/1920px-Passengers_exit_or_enter_Wuhan_Metro_system_by_QR_code_%281%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jarred Crowe', 'file': 'commons_106.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_Check_Poster_at_South_Geelong.jpg', 'title': 'File:QR Code Check Poster at South Geelong.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/3/34/QR_Code_Check_Poster_at_South_Geelong.jpg/1920px-QR_Code_Check_Poster_at_South_Geelong.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Mr.ちゅらさん', 'file': 'commons_107.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg', 'title': 'File:QR Code Ticket Gate at Konoikeshinden Station.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ea/QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg/1920px-QR_Code_Ticket_Gate_at_Konoikeshinden_Station.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Denkhenk', 'file': 'commons_108.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Code_wine_bottle_Saxony.jpg', 'title': 'File:QR Code wine bottle Saxony.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/eb/QR_Code_wine_bottle_Saxony.jpg/1920px-QR_Code_wine_bottle_Saxony.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Aaron Parecki', 'file': 'commons_109.jpg', 'kind': 'text', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Codez.jpg', 'title': 'File:QR Codez.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/19/QR_Codez.jpg/1920px-QR_Codez.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Yoh-Plus', 'file': 'commons_110.jpg', 'kind': 'text', 'license': 'CC BY 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_Ticket_for_Kitakyushu_Urban_Monorail.jpg', 'title': 'File:QR Ticket for Kitakyushu Urban Monorail.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/82/QR_Ticket_for_Kitakyushu_Urban_Monorail.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TheIndianExpress', 'file': 'commons_111.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_based_ticket_-_DMRC.jpg', 'title': 'File:QR based ticket - DMRC.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a4/QR_based_ticket_-_DMRC.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'خالد محمود', 'file': 'commons_112.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_cide_of_my_Business_Card.png', 'title': 'File:QR cide of my Business Card.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/f/f4/QR_cide_of_my_Business_Card.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_113.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign,_Charlois,_Rotterdam_(2021)_01.jpg', 'title': 'File:QR code Gemeente Rotterdam Stadsbeheer Gemaal 0026 sign, Charlois, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/ca/QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_01.jpg/1920px-QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_114.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign,_Charlois,_Rotterdam_(2021)_02.jpg', 'title': 'File:QR code Gemeente Rotterdam Stadsbeheer Gemaal 0026 sign, Charlois, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/2e/QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_02.jpg/1920px-QR_code_Gemeente_Rotterdam_Stadsbeheer_Gemaal_0026_sign%2C_Charlois%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_115.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Tsukubahotel_photo_from_screen.jpg', 'title': 'File:QR code Tsukubahotel photo from screen.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/12/QR_code_Tsukubahotel_photo_from_screen.jpg/1920px-QR_code_Tsukubahotel_photo_from_screen.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Tim2007viatge', 'file': 'commons_116.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Tsukubahotel_screenshot_of_photo_from_screen.png', 'title': 'File:QR code Tsukubahotel screenshot of photo from screen.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/3f/QR_code_Tsukubahotel_screenshot_of_photo_from_screen.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'FlippyFlink', 'file': 'commons_117.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_Wi-Fi_mobile_phone_camera_auto_recognition.png', 'title': 'File:QR code Wi-Fi mobile phone camera auto recognition.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/8/81/QR_code_Wi-Fi_mobile_phone_camera_auto_recognition.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_118.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_at_Museum_of_contemporary_art.JPG', 'title': 'File:QR code at Museum of contemporary art.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/48/QR_code_at_Museum_of_contemporary_art.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Flrngrds', 'file': 'commons_119.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_guestbook_sign_at_a_wedding.png', 'title': 'File:QR code guestbook sign at a wedding.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/a3/QR_code_guestbook_sign_at_a_wedding.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_120.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_is_on_the_wall.JPG', 'title': 'File:QR code is on the wall.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/44/QR_code_is_on_the_wall.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sharon Hahn Darlin', 'file': 'commons_121.jpg', 'kind': 'text', 'license': 'CC BY 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_menu,_Restautante_Kinich,_Izamal,_Yucatan,_Mexico.jpg', 'title': 'File:QR code menu, Restautante Kinich, Izamal, Yucatan, Mexico.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/1e/QR_code_menu%2C_Restautante_Kinich%2C_Izamal%2C_Yucatan%2C_Mexico.jpg/1920px-QR_code_menu%2C_Restautante_Kinich%2C_Izamal%2C_Yucatan%2C_Mexico.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'U.S. Fish and Wildlife Service Headquarters', 'file': 'commons_122.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_business_cards_(6878597700).jpg', 'title': 'File:QR code on business cards (6878597700).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/5b/QR_code_on_business_cards_%286878597700%29.jpg/1920px-QR_code_on_business_cards_%286878597700%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_123.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_01.jpg', 'title': 'File:QR code on food products in Israel 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/e3/QR_code_on_food_products_in_Israel_01.jpg/1920px-QR_code_on_food_products_in_Israel_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_124.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_04.jpg', 'title': 'File:QR code on food products in Israel 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/9/92/QR_code_on_food_products_in_Israel_04.jpg/1920px-QR_code_on_food_products_in_Israel_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_125.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_on_food_products_in_Israel_05.jpg', 'title': 'File:QR code on food products in Israel 05.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/8/88/QR_code_on_food_products_in_Israel_05.jpg/1920px-QR_code_on_food_products_in_Israel_05.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Thomas Nugent', 'file': 'commons_126.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_tram_ticket_activator_(geograph_4018212).jpg', 'title': 'File:QR code tram ticket activator (geograph 4018212).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/7/7a/QR_code_tram_ticket_activator_%28geograph_4018212%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Tim2007viatge', 'file': 'commons_127.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code_with_partly_japanese_text_not_in_QR_kanji_mode.png', 'title': 'File:QR code with partly japanese text not in QR kanji mode.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/b/bf/QR_code_with_partly_japanese_text_not_in_QR_kanji_mode.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Violetova', 'file': 'commons_128.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_code.JPG', 'title': 'File:QR code.JPG', 'url': 'https://upload.wikimedia.org/wikipedia/commons/4/4a/QR_code.JPG?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Harald Groven', 'file': 'commons_129.jpg', 'kind': 'text', 'license': 'CC BY-SA 2.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_codes_for_mobile_pay_in_China.jpg', 'title': 'File:QR codes for mobile pay in China.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c3/QR_codes_for_mobile_pay_in_China.jpg/1920px-QR_codes_for_mobile_pay_in_China.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'U.S. Fish and Wildlife Service Headquarters', 'file': 'commons_130.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:QR_codes_on_refuge_staff_business_cards.jpg', 'title': 'File:QR codes on refuge staff business cards.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/0/08/QR_codes_on_refuge_staff_business_cards.jpg/1920px-QR_codes_on_refuge_staff_business_cards.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'M3zzz00', 'file': 'commons_131.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:QR_kod_za_kupnju_digitalne_ZET_karte.jpg', 'title': 'File:QR kod za kupnju digitalne ZET karte.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f8/QR_kod_za_kupnju_digitalne_ZET_karte.jpg/1920px-QR_kod_za_kupnju_digitalne_ZET_karte.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Christian Michelides', 'file': 'commons_132.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_(Steyr).jpg', 'title': 'File:QR-Code Stolperstein für Luise Kohn (Steyr).jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ef/QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_%28Steyr%29.jpg/1920px-QR-Code_Stolperstein_f%C3%BCr_Luise_Kohn_%28Steyr%29.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Flrngrds', 'file': 'commons_133.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:QR-code_guestbook_at_a_wedding_reception.jpg', 'title': 'File:QR-code guestbook at a wedding reception.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/3/34/QR-code_guestbook_at_a_wedding_reception.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Sayvhior', 'file': 'commons_134.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr_code_embedded_poster_for_publicity.png', 'title': 'File:Qr code embedded poster for publicity.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/a/ad/Qr_code_embedded_poster_for_publicity.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Jbuket', 'file': 'commons_135.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-nyvky.png', 'title': 'File:Qr-nyvky.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/61/Qr-nyvky.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Jbuket', 'file': 'commons_136.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-ticket_Kyiv_09-2025.jpg', 'title': 'File:Qr-ticket Kyiv 09-2025.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/a1/Qr-ticket_Kyiv_09-2025.jpg/1920px-Qr-ticket_Kyiv_09-2025.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Jbuket', 'file': 'commons_137.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Qr-ticket_Kyiv_2023.jpg', 'title': 'File:Qr-ticket Kyiv 2023.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/9/9b/Qr-ticket_Kyiv_2023.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Dgho', 'file': 'commons_138.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quarantine_Vinnytsia_2.jpg', 'title': 'File:Quarantine Vinnytsia 2.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/0/09/Quarantine_Vinnytsia_2.jpg/1920px-Quarantine_Vinnytsia_2.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_139.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_01.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/4/44/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_01.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_140.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_02.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/c/c7/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_02.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_141.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_03.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/5/59/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_03.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Donald Trung Quoc Don (Chữ Hán: 徵國單) - Wikimedia Commons - © CC BY-SA 4.0 International.(Want to use this image?)Origina', 'file': 'commons_142.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Quick_Response_Code_on_a_banana_sticker,_Hillegersberg,_Rotterdam_(2021)_04.jpg', 'title': 'File:Quick Response Code on a banana sticker, Hillegersberg, Rotterdam (2021) 04.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/1/17/Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_04.jpg/1920px-Quick_Response_Code_on_a_banana_sticker%2C_Hillegersberg%2C_Rotterdam_%282021%29_04.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': '', 'file': 'commons_143.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Robe_%C3%A0_l%27Anglaise_MET_2014.138a,_b_TQR_B.jpg', 'title': "File:Robe à l'Anglaise MET 2014.138a, b TQR B.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/22/Robe_%C3%A0_l%27Anglaise_MET_2014.138a%2C_b_TQR_B.jpg/1920px-Robe_%C3%A0_l%27Anglaise_MET_2014.138a%2C_b_TQR_B.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Joshis.wiki', 'file': 'commons_144.jpg', 'kind': 'text', 'license': 'CC BY-SA 3.0', 'source': 'https://commons.wikimedia.org/wiki/File:SPAYD_stored_in_the_QR_code.png', 'title': 'File:SPAYD stored in the QR code.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/e/e5/SPAYD_stored_in_the_QR_code.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Cedric Neve', 'file': 'commons_145.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Sample_EPC_QR_code.png', 'title': 'File:Sample EPC QR code.png', 'url': 'https://upload.wikimedia.org/wikipedia/commons/6/6c/Sample_EPC_QR_code.png?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'TonnyTW 0907P', 'file': 'commons_146.jpg', 'kind': 'text', 'license': 'CC0', 'source': 'https://commons.wikimedia.org/wiki/File:Shi_Jie_Soymilk_King_menu_20240904.jpg', 'title': 'File:Shi Jie Soymilk King menu 20240904.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/0/07/Shi_Jie_Soymilk_King_menu_20240904.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Nicolas1981', 'file': 'commons_147.jpg', 'kind': 'text', 'license': 'Public domain', 'source': 'https://commons.wikimedia.org/wiki/File:Shibuya-giant-barcode.jpg', 'title': 'File:Shibuya-giant-barcode.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/a/aa/Shibuya-giant-barcode.jpg/1920px-Shibuya-giant-barcode.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Solomon203', 'file': 'commons_148.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sophia_Vera_Lu%27s_business_card_20241012.jpg', 'title': "File:Sophia Vera Lu's business card 20241012.jpg", 'url': 'https://upload.wikimedia.org/wikipedia/commons/d/d9/Sophia_Vera_Lu%27s_business_card_20241012.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail_unscaled'}, {'artist': 'Chenspec', 'file': 'commons_149.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_01.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 01.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/e/ec/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_01.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_01.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_150.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_02.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 02.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/2/20/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_02.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_02.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}, {'artist': 'Chenspec', 'file': 'commons_151.jpg', 'kind': 'text', 'license': 'CC BY-SA 4.0', 'source': 'https://commons.wikimedia.org/wiki/File:Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer,_April_2024_03.jpg', 'title': 'File:Sticker at the Haim Sheba Medical Center - Tel Hashomer, April 2024 03.jpg', 'url': 'https://upload.wikimedia.org/wikipedia/commons/thumb/f/f9/Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_03.jpg/1920px-Sticker_at_the_Haim_Sheba_Medical_Center_-_Tel_Hashomer%2C_April_2024_03.jpg?utm_source=commons.wikimedia.org&utm_campaign=imageinfo&utm_content=thumbnail'}]*

kind (qr/barcode/text), file, title, url, source, license, artist.

* **Type:**
  Manifest records

### inkmap.corpus.attribution_text(records=None)

Render the attribution block required by the CC BY / CC BY-SA images.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### inkmap.corpus.cache_dir()

Where fetched images live.

Honours `INKMAP_CORPUS_DIR`, else the XDG cache location. Test data is neither code
nor user configuration, so it does not belong beside the package: a wheel install
would make the package directory read-only, and a reinstall would silently discard
a 120 MB download.

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### inkmap.corpus.fetch(`*`, kind=None, limit=None, dest=None, pace=1.1, attempts=5)

Download the corpus (skipping anything already cached) and return local paths.

Commons rate-limits hard and answers with HTTP 429 rather than queueing, so
requests are paced and retried with exponential backoff. A full cold fetch takes
several minutes; it is incremental, so interrupting and re-running is safe.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)]

### inkmap.corpus.items(`*`, kind=None, dest=None)

Yield `(path, record)` for every cached corpus image, optionally by kind.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/typing.html#typing.Iterator)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path), [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)]]

### inkmap.corpus.kinds()

How many records of each mark kind the manifest holds.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`int`](https://docs.python.org/3/builtins/functions.html#int)]


# _autosummary/inkmap.coverage.html.md

# inkmap.coverage

Per-pixel foreground coverage: the 0..1 value, and which one you want.

Three different 0..1 quantities get conflated by “how foreground is this pixel”. They
answer different questions, and mixing them produces numbers that mean nothing:

**Coverage** ([`coverage_map()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.coverage_map), [`observed_coverage()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.observed_coverage)) is *physical*: the
fraction of the pixel’s area lying under foreground. ISO 12647-2:2013 3.1 calls this
**area coverage**. A pixel straddling a mark’s edge genuinely is 0.37 foreground. The
same quantity is the matting **alpha** (identical, for opaque marks), the
remote-sensing **fractional abundance** of an endmember in a **mixed pixel**, and the
medical-imaging **partial volume fraction**.

**Confidence** ([`confidence()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.confidence)) is *epistemic*: how sure we are of the label. This
is what the user’s “probability that the pixel is foreground” means when the underlying
reality is genuinely binary. A pixel deep inside a mark has coverage 1.0 and confidence
1.0; one in a blown-out highlight may have modelled coverage 1.0 and confidence near 0.

**Weight** ([`measurement_weight()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.measurement_weight)) is *operational*: how safe the pixel is to
measure, given that blur spreads signal across boundaries. It is the only one that
should gate a physical measurement.

## Two routes to coverage

*Modelled* ([`coverage_map()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.coverage_map)): the shape is known, so back-project a supersampled
grid of each pixel through the transform and ask the model. Exact up to the
supersampling rate, immune to lighting, and the right default. It answers “where should
the foreground be”.

*Observed* ([`observed_coverage()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.observed_coverage)): normalise the photograph between a background
endpoint and a solid-foreground endpoint. This is the Murray-Davies inversion, and it
answers “where is the foreground actually” – so it is the one that can see a printing
defect. It returns an *apparent* (optical) coverage, inflated relative to geometric
coverage by lateral light scattering in the substrate (the Yule-Nielsen effect), which
is why the two routes disagree.

### Functions

| [`coverage_map`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.coverage_map)(model, transform, image_shape, \*)   | Area fraction of each pixel covered by the model's foreground, in `[0, 1]`.   |
|----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| [`observed_coverage`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.observed_coverage)(gray, placement, \*[, ...])     | Apparent coverage read from the photograph itself (Murray-Davies).            |
| [`confidence`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.confidence)(gray, placement, coverage, \*[, ...])  | How much to trust the coverage value at each pixel, in `[0, 1]`.              |
| [`measurement_weight`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.measurement_weight)(coverage, \*[, ...])           | Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.           |
| [`region_map`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.region_map)(placement, coverage, \*[, ...])        | Four-way `Region` label array from a coverage map and a placement.            |
| [`estimate_blur_sigma`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.estimate_blur_sigma)(gray, placement)              | Estimate imaging blur sigma, in pixels, from the mark's own edges.            |

### inkmap.coverage.confidence(gray, placement, coverage, `*`, polarity=Polarity.FOREGROUND_IS_DARK)

How much to trust the coverage value at each pixel, in `[0, 1]`.

Distinct from coverage. Three things erode it, combined multiplicatively:

* **Model/image disagreement** – where the observed value contradicts the modelled
  coverage, one of them is wrong. This is what catches foreground that failed to
  print, a torn label, or a mis-fitted transform.
* **Clipping** – saturated or crushed pixels carry no photometric information.
* **Edge proximity** – mixed pixels are inherently less certain, and their value
  depends on sub-pixel geometry known only to ~0.5 px.

* **Return type:**
  `ndarray`

### inkmap.coverage.coverage_map(model, transform, image_shape, `*`, samples=8)

Area fraction of each pixel covered by the model’s foreground, in `[0, 1]`.

Each pixel is probed at `samples**2` sub-positions on a regular grid at sub-pixel
centres; each probe is back-projected into model coordinates and passed to
`Model.occupancy()`. The mean is the covered area fraction – ordinary
supersampled area coverage, the same quantity a renderer’s anti-aliasing computes.

Values are quantised to `1/samples**2`, so `samples` sets the accuracy floor.
Only the model’s bounding box is evaluated, so a mark occupying 2% of a 12 MP photo
costs 2% of the work.

* **Return type:**
  `ndarray`

### inkmap.coverage.estimate_blur_sigma(gray, placement)

Estimate imaging blur sigma, in pixels, from the mark’s own edges.

Sizing the measurement margin needs this. Estimated by finding the sigma whose
blurred ideal coverage best matches the photograph.

Returns `nan` when the minimum lands at the top of the search range: that is the
search running out of room, not a measurement – the modelled shape and the
photograph do not correspond – and reporting the boundary value would silently size
the measurement margin from noise.

* **Return type:**
  [`float`](https://docs.python.org/3/builtins/functions.html#float)

### inkmap.coverage.measurement_weight(coverage, `*`, blur_sigma=None, radius=None, inside=None, kind='foreground', sigmas=2.0)

Blur-aware weight in `[0, 1]`: how safe each pixel is to *measure*.

Coverage says a pixel lies entirely under foreground. That is necessary but not
sufficient: the point spread function leaks neighbouring signal into interior
pixels, and that contamination has a different footprint from partial area
coverage – so no coverage-based weighting removes it. The fix is spatial: require
a pixel’s whole neighbourhood to be foreground, out to the radius the blur reaches.

Implemented as grayscale morphological erosion of the coverage map, which is exactly
“the minimum coverage within radius r” – continuous rather than a hard mask, so a
pixel one step from an edge is down-weighted rather than trusted or discarded.

Give either `radius` (pixels, wins if both are given) or `blur_sigma`, from
which the radius is `sigmas * blur_sigma`.

* **Return type:**
  `ndarray`

### inkmap.coverage.observed_coverage(gray, placement, `*`, polarity=Polarity.FOREGROUND_IS_DARK, yule_nielsen_n=1.0, percentile=5.0)

Apparent coverage read from the photograph itself (Murray-Davies).

Endmember values are estimated from the mark’s own pixels – its background region
gives the substrate endpoint, its foreground core the solid endpoint – so no
external calibration target is needed. Percentiles rather than extremes, so a
specular highlight cannot define an endpoint.

`yule_nielsen_n` > 1 compensates for lateral light scattering in the substrate,
which otherwise inflates apparent coverage above geometric coverage. n = 1 is plain
Murray-Davies; the right value is substrate- and wavelength-specific and should be
fitted, not guessed.

The result is *apparent*, not geometric, coverage. Do not silently substitute it
for [`coverage_map()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.coverage_map).

* **Return type:**
  `ndarray`

### inkmap.coverage.region_map(placement, coverage, `*`, threshold=0.5, margin_units=4.0)

Four-way `Region` label array from a coverage map and a placement.

* **Return type:**
  `ndarray`


# _autosummary/inkmap.synth.html.md

# inkmap.synth

Synthetic scenes with exact ground truth.

Real photographs cannot validate a coverage map. Nobody can hand-label what fraction of
a pixel is foreground, and no public dataset carries per-pixel coverage ground truth for
printed marks – the document-binarisation benchmarks (DIBCO) are binary. So the only
way to measure whether a 0..1 output is *right* is to render scenes whose true coverage
is known analytically.

The trick that makes it exact: render the image *from* the coverage map. Supersample the
model through a known transform to get true coverage, then form the clean image as
`255 * (1 - coverage)`. Ground truth and stimulus are the same object by construction,
and any degradation applied afterwards (blur, noise, gradient, glare, JPEG) leaves the
ground truth correct.

Works for any model, so a text or logo pipeline is validated the same way as a QR one.
Real photographs remain essential for *detection* rate – see [`inkmap.corpus`](_autosummary/inkmap.corpus.html.md#module-inkmap.corpus).

### Functions

| [`render`](_autosummary/inkmap.synth.html.md#inkmap.synth.render)([model, size, pixels_per_unit, ...])      | Render one synthetic photograph of `model` with exact ground-truth coverage.                                           |
|---------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------|
| [`qr_model`](_autosummary/inkmap.synth.html.md#inkmap.synth.qr_model)([payload, error])                       | A QR [`MatrixModel`](_autosummary/inkmap.models.html.md#inkmap.models.MatrixModel), from `payload` via segno. |
| [`default_matrix`](_autosummary/inkmap.synth.html.md#inkmap.synth.default_matrix)()                                 | The shipped QR module matrix (a real version-3 symbol), True = dark module.                                            |
| [`degrade`](_autosummary/inkmap.synth.html.md#inkmap.synth.degrade)(image, \*[, blur, noise, gradient, ...]) | Apply a capture-order degradation chain to a float image, returning uint8.                                             |
| [`nested_square`](_autosummary/inkmap.synth.html.md#inkmap.synth.nested_square)(side[, rings])                     | A square mark as a `(side, side)` cell grid: foreground, then alternating rings.                                       |
| [`mark_sheet`](_autosummary/inkmap.synth.html.md#inkmap.synth.mark_sheet)()                                     | A card of square registration marks, and where each one's centre truly is.                                             |
| [`render_patch`](_autosummary/inkmap.synth.html.md#inkmap.synth.render_patch)(\*[, size, patch_bgr, ...])         | Render a uniform colour patch centred on a paper strip, over a background.                                             |

### Classes

| [`Scene`](_autosummary/inkmap.synth.html.md#inkmap.synth.Scene)(image, coverage, transform, model[, ...])   | A synthetic image together with the truth used to make it.                        |
|----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| [`PatchScene`](_autosummary/inkmap.synth.html.md#inkmap.synth.PatchScene)(image, patch_quad, paper_quad[, ...])  | A synthetic colour photograph of a printed patch on a paper strip, and its truth. |

### *class* inkmap.synth.PatchScene(image, patch_quad, paper_quad, params=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A synthetic colour photograph of a printed patch on a paper strip, and its truth.

#### image *: ndarray*

(H, W, 3) uint8 BGR.

#### paper_quad *: ndarray*

(4, 2) true image corners of the paper strip, in the same order.

#### patch_quad *: ndarray*

(4, 2) true image corners of the patch, clockwise from its top-left.

### *class* inkmap.synth.Scene(image, coverage, transform, model, params=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A synthetic image together with the truth used to make it.

#### coverage *: ndarray*

(H, W) float32 exact foreground area coverage.

#### image *: ndarray*

(H, W) uint8 grayscale.

#### transform *: ndarray*

(3, 3) true model -> image mapping.

### inkmap.synth.default_matrix()

The shipped QR module matrix (a real version-3 symbol), True = dark module.

Shipped so that [`render()`](_autosummary/inkmap.synth.html.md#inkmap.synth.render) – and therefore the test suite and every example –
works on a bare `pip install inkmap`, with no optional dependency.

* **Return type:**
  `ndarray`

### inkmap.synth.degrade(image, `*`, blur=0.0, noise=0.0, gradient=0.0, glare=0.0, jpeg_quality=None, rng=None)

Apply a capture-order degradation chain to a float image, returning uint8.

* **Return type:**
  `ndarray`

### inkmap.synth.mark_sheet()

A card of square registration marks, and where each one’s centre truly is.

Three bullseyes and a solid square at the corners, as on an OMR form, and two QR
finder patterns inside: 700 x 500 cells, marks 50 cells (42 for a finder). Render it
with [`render()`](_autosummary/inkmap.synth.html.md#inkmap.synth.render) at about 1.2 pixels per cell for ~60 px marks. Returns
`(model, truth)`, `truth` being `(centre_uv, rings)` per mark in model units,
so `cv2.perspectiveTransform` through a scene’s transform gives the true image
centres.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`MatrixModel`](_autosummary/inkmap.models.grid.html.md#inkmap.models.grid.MatrixModel), [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`float`](https://docs.python.org/3/builtins/functions.html#float), [`float`](https://docs.python.org/3/builtins/functions.html#float)], [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)]]]

### inkmap.synth.nested_square(side, rings=())

A square mark as a `(side, side)` cell grid: foreground, then alternating rings.

`rings` are the sides of the nested squares as fractions of `side`, outermost
first, alternating background and foreground. Each must leave an equal whole number
of cells on both sides, or the mark would be off-centre – that is an error.

```pycon
>>> nested_square(7, (5 / 7, 3 / 7)).astype(int)[3]
array([1, 0, 1, 1, 1, 0, 1])
```

* **Return type:**
  `ndarray`

### inkmap.synth.qr_model(payload=None, `*`, error='m')

A QR [`MatrixModel`](_autosummary/inkmap.models.html.md#inkmap.models.MatrixModel), from `payload` via segno.

With no payload, uses the shipped matrix and needs no dependency. Uses
`segno.make_qr` rather than `segno.make`: the latter may return a Micro QR for
short payloads, a different symbology with different module counts.

* **Return type:**
  [`MatrixModel`](_autosummary/inkmap.models.grid.html.md#inkmap.models.grid.MatrixModel)

### inkmap.synth.render(model=None, `*`, size=800, pixels_per_unit=10.0, perspective=0.0, rotation=0.0, blur=0.0, noise=0.0, gradient=0.0, glare=0.0, jpeg_quality=None, samples=8, rng=None)

Render one synthetic photograph of `model` with exact ground-truth coverage.

Degradations are applied in capture order – geometry, then optics (blur, glare),
then illumination, then sensor noise, then compression – because any other order
models a camera that does not exist. `perspective` jitters the four corners by
that fraction of the mark’s span; `rotation` is in degrees; `gradient` is the
fractional illumination falloff across the frame.

* **Return type:**
  [`Scene`](_autosummary/inkmap.synth.html.md#inkmap.synth.Scene)

### inkmap.synth.render_patch(`*`, size=(600, 800), patch_bgr=(60.0, 110.0, 200.0), paper_bgr=(232.0, 236.0, 238.0), background_bgr=(70.0, 80.0, 95.0), patch_size=(40.0, 24.0), paper_size=(100.0, 32.0), pixels_per_unit=6.0, centre=None, perspective=0.0, rotation=0.0, blur=0.0, noise=0.0, gradient=0.0, background_texture=0.0, supersample=8, rng=None)

Render a uniform colour patch centred on a paper strip, over a background.

Model space is the strip’s own, in units: a `paper_size` strip with a
`patch_size` patch at its centre, mapped into the frame at `pixels_per_unit`
around `centre` (the frame’s centre by default), then rotated by `rotation`
degrees and its corners jittered by `perspective` of the strip’s span. Edges are
anti-aliased by drawing at `supersample` times the resolution and area-averaging,
so the true patch quad is exact to that sampling. `background_texture` adds
low-frequency blotches of that many grey levels to the background (a table, a
cloth). Degradations then apply per channel, as in [`degrade()`](_autosummary/inkmap.synth.html.md#inkmap.synth.degrade).

* **Return type:**
  [`PatchScene`](_autosummary/inkmap.synth.html.md#inkmap.synth.PatchScene)


# _autosummary/inkmap.types.html.md

# inkmap.types

The data types the whole package speaks in.

Naming here is deliberate, because the obvious names are traps:

* The two classes inside a mark’s footprint are `FOREGROUND` and `BACKGROUND`,
  **not** dark and light. Dark/light describe *appearance*, and appearance inverts:
  white-on-black print, reflectance-reversed symbols (explicitly permitted by ISO/IEC
  18004 for QR), and any inverted imaging modality all swap which class is dark. A
  `dark_mask` would then silently mean foreground in one image and background in the
  next. [`Polarity`](_autosummary/inkmap.types.html.md#inkmap.types.Polarity) carries that mapping explicitly instead.
* `BACKGROUND` is scoped to *within the mark’s footprint*. The clear margin around
  the mark is `MARGIN` and everything else is `OUTSIDE`, so the ambiguity that
  makes a bare “background” dangerous – substrate inside the mark, or everything that
  is not the mark? – cannot arise.
* The continuous value is `coverage`, after ISO 12647-2:2013 3.1 *area coverage*,
  “ratio of the area covered with ink to the entire area” – the only term in any
  standard whose definition is literally the quantity computed here.

See `docs/terminology.md` for the full cross-field mapping.

### Classes

| [`InkMap`](_autosummary/inkmap.types.html.md#inkmap.types.InkMap)(coverage, region, placement[, ...])        | Per-pixel foreground coverage for one placement, plus the geometry it came from.   |
|----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------|
| [`Placement`](_autosummary/inkmap.types.html.md#inkmap.types.Placement)(model, transform, quad[, locator, ...]) | A located instance of a model: which shape, and where it sits in the image.        |
| [`Polarity`](_autosummary/inkmap.types.html.md#inkmap.types.Polarity)(\*values)                                | Which apparent-brightness state the foreground corresponds to.                     |
| [`Region`](_autosummary/inkmap.types.html.md#inkmap.types.Region)(\*values)                                  | Four-way pixel classification.                                                     |

### *class* inkmap.types.InkMap(coverage, region, placement, polarity=Polarity.FOREGROUND_IS_DARK, weight=None, blur_sigma=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Per-pixel foreground coverage for one placement, plus the geometry it came from.

`coverage` is *geometric* area coverage: the fraction of each pixel’s area lying
under foreground. It is not an optical/reflectance-derived coverage (which lateral
light scattering in the substrate inflates – the Murray-Davies/Yule-Nielsen
effect), and it is not a probability. See `confidence()` for that.

#### background_mask(`*`, threshold=0.5)

Bare-substrate pixels within the mark’s footprint (not the margin).

* **Return type:**
  `ndarray`

#### blur_sigma *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Estimated image blur (px). `nan` means estimation failed – typically because
the modelled shape and the photograph do not correspond.

#### coverage *: ndarray*

(H, W) float32 in [0, 1]. Zero outside the mark.

#### foreground_mask(`*`, threshold=0.5)

Boolean foreground mask by thresholding coverage. Fine for display and
labelling; for anything photometric use [`inkmap.measurement_mask()`](_autosummary/inkmap.html.md#inkmap.measurement_mask)
instead, which accounts for blur.

* **Return type:**
  `ndarray`

#### inside_mask(`*`, margin=False)

Every pixel within the mark’s footprint. With `margin=True`, include the
clear surround as well.

* **Return type:**
  `ndarray`

#### margin_mask()

The clear surround – an alternative reference region.

* **Return type:**
  `ndarray`

#### region *: ndarray*

(H, W) uint8 of [`Region`](_autosummary/inkmap.types.html.md#inkmap.types.Region) values.

#### weight *: ndarray | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

(H, W) float32 in [0, 1] – the blur-aware measurement weight, and the **only**
channel that should gate a physical measurement. Coverage is geometric and ignores
the point spread function; confidence is epistemic and says nothing about
partial-area contamination. See [`inkmap.coverage.measurement_weight()`](_autosummary/inkmap.coverage.html.md#inkmap.coverage.measurement_weight).

### *class* inkmap.types.Placement(model, transform, quad, locator='', payload=None, refined=False, score=None, metadata=dict())

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A located instance of a model: which shape, and where it sits in the image.

`transform` is the bridge the whole package is built on – a 3x3 homography from
*model space* (the model’s own units, origin at its top-left) to image pixels. The
quad is just its image under that transform, kept for convenience.

#### locator *: [str](https://docs.python.org/3/builtins/stdtypes.html#str)* *= ''*

Which locator strategy produced this.

#### payload *: [str](https://docs.python.org/3/builtins/stdtypes.html#str) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Decoded content, when the locator happened to decode something. Never required:
decoding is not the point, and a barely-deposited mark may locate but not decode.

#### *property* pixels_per_feature *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels across the model’s smallest feature.

**This** is the resolution figure that governs whether a trustworthy
measurement is possible – not [`pixels_per_unit`](_autosummary/inkmap.types.html.md#inkmap.types.Placement.pixels_per_unit). A model unit is not a
feature: a QR module is both, but a glyph rendered onto a 512-cell raster has
strokes tens of cells wide, so pixels-per-unit there would understate the real
resolution by that factor and declare every image unmeasurable.

#### *property* pixels_per_unit *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Image pixels per model unit.

For a QR symbol a “unit” is one module; for a barcode, one narrow bar; for a
raster model, one raster cell. Use [`pixels_per_feature`](_autosummary/inkmap.types.html.md#inkmap.types.Placement.pixels_per_feature) to reason about
whether the image resolves the mark.

#### quad *: ndarray*

(4, 2) float32 image-space corners of the model’s extent, in the *model’s* own
order (its top-left first), not re-sorted into image order. Re-sorting by
coordinate sum/difference – a common idiom – silently mislabels corners once the
mark is rotated past 45 degrees, which rotates the model and corrupts every derived
mask while leaving it looking plausible.

#### score *: [float](https://docs.python.org/3/builtins/functions.html#float) | [None](https://docs.python.org/3/builtins/constants.html#None)* *= None*

Alignment score from refinement, if it ran. A proxy for geometric fit quality.

#### transform *: ndarray*

(3, 3) float64, model coordinates -> image pixels.

#### *property* units_per_pixel *: [float](https://docs.python.org/3/builtins/functions.html#float)*

Model units spanned by one image pixel, averaged over the two axes.

### *class* inkmap.types.Polarity(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Which apparent-brightness state the foreground corresponds to.

Carried explicitly so that no appearance word ever has to stand in for a physical
class. Flipping this is the supported way to handle inverted print and inverted
imaging, rather than inverting masks at the call site.

#### FOREGROUND_IS_DARK *= 0*

ink absorbs, so the mark reads darker than the substrate.

* **Type:**
  The usual case

#### FOREGROUND_IS_LIGHT *= 1*

the mark reads brighter than the substrate.

* **Type:**
  Reversed

### *class* inkmap.types.Region(\*values)

Bases: [`IntEnum`](https://docs.python.org/3/library/enum.html#enum.IntEnum)

Four-way pixel classification.

Not a matting *trimap*: a trimap’s third class is “unknown/undecided”, whereas
every class here is a decided statement about location.

#### BACKGROUND *= 2*

Bare substrate within the mark’s footprint.

#### FOREGROUND *= 3*

The mark itself – printed ink, toner, engraving, whatever laid it down.

#### MARGIN *= 1*

The clear surround a mark is specified to have – a QR quiet zone, a barcode
light margin, the whitespace around a glyph. Guaranteed background, contiguous, and
free of edge effects from neighbouring foreground, which often makes it a better
reference region than the background *inside* the mark.

#### OUTSIDE *= 0*

Outside the mark and its margin.


# _autosummary/inkmap.viz.html.md

# inkmap.viz

Visual overlays, for checking that a result is actually right.

Coverage maps are the kind of output that looks plausible when it is subtly wrong – a
half-unit offset or a quarter-turn rotation of the model both produce a mask of the
right shape, size and density. Looking at it is the cheapest way to catch that class of
error, so this is a first-class part of the workflow rather than a nicety.

Only needs OpenCV and numpy; nothing here imports matplotlib.

### Module Attributes

| [`REGION_COLORS`](_autosummary/inkmap.viz.html.md#inkmap.viz.REGION_COLORS)   | BGR colours per region.   |
|------------------------------------------------------------------|---------------------------|

### Functions

| [`overlay`](_autosummary/inkmap.viz.html.md#inkmap.viz.overlay)(image, ink_map, \*[, alpha, ...])   | Blend the region map over the original image.                                |
|----------------------------------------------------------------------------------------------|------------------------------------------------------------------------------|
| [`panel`](_autosummary/inkmap.viz.html.md#inkmap.viz.panel)(image, ink_map, \*[, crop])           | Four-pane contact sheet: original | overlay | coverage | measurement weight. |
| [`colorize_coverage`](_autosummary/inkmap.viz.html.md#inkmap.viz.colorize_coverage)(coverage)                 | (H, W) float coverage -> BGR heatmap.                                        |
| [`colorize_regions`](_autosummary/inkmap.viz.html.md#inkmap.viz.colorize_regions)(region)                    | (H, W) region labels -> BGR image.                                           |

### inkmap.viz.REGION_COLORS *: [dict](https://docs.python.org/3/builtins/stdtypes.html#dict)[[int](https://docs.python.org/3/builtins/functions.html#int), [tuple](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[int](https://docs.python.org/3/builtins/functions.html#int), [int](https://docs.python.org/3/builtins/functions.html#int), [int](https://docs.python.org/3/builtins/functions.html#int)]]* *= {Region.OUTSIDE: (0, 0, 0), Region.MARGIN: (90, 90, 90), Region.BACKGROUND: (200, 140, 60), Region.FOREGROUND: (60, 90, 230)}*

BGR colours per region. Foreground warm, background cool, margin neutral.

### inkmap.viz.colorize_coverage(coverage)

(H, W) float coverage -> BGR heatmap. Partial coverage is what to look at.

* **Return type:**
  `ndarray`

### inkmap.viz.colorize_regions(region)

(H, W) region labels -> BGR image.

* **Return type:**
  `ndarray`

### inkmap.viz.overlay(image, ink_map, `*`, alpha=0.45, draw_quad=True, draw_grid=False)

Blend the region map over the original image.

`draw_grid` overlays the fitted model grid, which is the fastest way to see a
mis-fitted transform: if the lines do not sit on the mark’s own boundaries, every
downstream number is wrong no matter how clean the mask looks.

* **Return type:**
  `ndarray`

### inkmap.viz.panel(image, ink_map, `*`, crop=True)

Four-pane contact sheet: original | overlay | coverage | measurement weight.

The last two panes are the ones worth studying. Coverage should show a thin soft
fringe along every foreground boundary; weight should show that fringe eaten away,
leaving only interiors. If weight is empty, the image cannot support a measurement.

* **Return type:**
  `ndarray`


# ai-agents.html.md

# For AI agents

`inkmap` ships artifacts for coding agents alongside its code. This page lists
them, says where each lives in the repository, and points at the
machine-readable copies of this documentation.

## Skills

Skills are folders holding a `SKILL.md` (the [Agent Skills](https://agentskills.io) format): a description that tells an agent when to use it and a body with the procedure. Install one into your agent with `gh skill` (any host: `--agent claude-code`, `copilot`, `cursor`, `codex`, `gemini`), or use the copy bundled in the wheel.

### `inkmap-usage`

Use when you need per-pixel foreground/background separation of a printed mark in a photograph — a QR code, barcode, printed text, logo, or any shape you can model — or when you need to MEASURE something about the mark itself (its reflectance, density, colour, how much of it actually printed) rather than decode it. Triggers on “which pixels are the ink”, “segment the QR code”, “measure the printed area”, “ink coverage”, “foreground mask for this mark”, “is this print defective”, “compare two exposures of a label”, “subpixel mask”, “measure the barcode not read it”. Covers choosing a model, the corner-order trap, which of the three 0–1 channels to use for what, and the measurability gate that stops you reporting a number biased by tens of percent.

```bash
gh skill install thorwhalen/inkmap inkmap-usage --agent claude-code
```

Source: [`inkmap/data/skills/inkmap-usage`](https://github.com/thorwhalen/inkmap/tree/HEAD/inkmap/data/skills/inkmap-usage) (bundled with the pip package).

### `inkmap-dev-validation`

Read before changing anything in inkmap that could move a number — geometry, coverage rasterisation, refinement, blur estimation, measurement weighting, or a locator — and before regenerating docs/methods-and-results.md or docs/validation.md. Covers the three validation tiers (synthetic ground truth, real-photograph round-trip, corpus detection), how to run each, which numbers live in which document, and the half-pixel convention failures that any of these changes can silently reintroduce. Triggers on “regenerate the benchmarks”, “update the validation numbers”, “the report is stale”, “did that change accuracy”, or any edit to coverage.py / geometry.py / models/ / locate/.

```bash
gh skill install thorwhalen/inkmap inkmap-dev-validation --agent claude-code
```

Source: [`skills/inkmap-dev-validation`](https://github.com/thorwhalen/inkmap/tree/HEAD/skills/inkmap-dev-validation).

The bundled skills are also on disk after `pip install inkmap`, under the package’s `data/skills/` directory; link them into an agent without network access with `skill link-skills <that directory>`.

## Machine-readable documentation

This site publishes the same documentation in forms that fit an agent’s context window:

- [`llms.txt`](https://thorwhalen.github.io/inkmap/llms.txt): an index of every page with a one-line description ([llms.txt](https://llmstxt.org) format)
- [`inkmap.md`](https://thorwhalen.github.io/inkmap/inkmap.md): the whole documentation as one Markdown file
- `<page>.html.md`: a rendered Markdown twin of every page, advertised from each page’s `<head>` with `<link rel="alternate" type="text/markdown">`
- [`objects.inv`](https://thorwhalen.github.io/inkmap/objects.inv): the Sphinx inventory: a symbol-to-URL index (`sphobjinv convert plain objects.inv -`)


# about-this-build.html.md

# About this build

This documentation was built on **2026-12-23 21:44 UTC** from commit b61ebbb on branch main, for **inkmap 0.1.10** (from pyproject.toml).

#### WARNING
The documentation and the package may be misaligned:

- The documented version (0.1.10) is behind the latest release on PyPI (0.1.11): `pip install inkmap` gives newer code than these docs describe.

## Source

|                     |                                          |
|---------------------|------------------------------------------|
| Commit              | b61ebbba0ea4964c2e3c6d0bb96fbca2a7843ad1 |
| Branch              | main                                     |
| Tags at this commit | none                                     |
| Working tree        | clean                                    |
| Remote              | https://github.com/thorwhalen/inkmap     |

## Continuous integration

|              |                                                                               |
|--------------|-------------------------------------------------------------------------------|
| Repository   | thorwhalen/inkmap                                                             |
| Run          | 51444659967                                                                   |
| Ref          | refs/heads/main                                                               |
| Event commit | b61ebbba0ea4964c2e3c6d0bb96fbca2a7843ad1 (in the history of the built commit) |

## Tools

|          |         |
|----------|---------|
| epythet  | 0.2.32  |
| Sphinx   | 9.1.1   |
| docutils | 0.22.4  |
| Python   | 3.12.16 |

## Configuration as resolved

|               |                                         |
|---------------|-----------------------------------------|
| theme         | auto (Sphinx theme sphinxawesome_theme) |
| accent        | #006883                                 |
| api_generator | autosummary                             |
| ignore        | tests/, scrap/, examples/               |
| agent_outputs | true                                    |
| aggregates    | md                                      |
| ai_artifacts  | true                                    |

## Package on PyPI

Latest release: 0.1.11, newer than the documented version (0.1.10).

## Reproduce

```bash
git clone https://github.com/thorwhalen/inkmap && cd inkmap
git checkout b61ebbba0ea4964c2e3c6d0bb96fbca2a7843ad1
pip install "epythet==0.2.32"
epythet quickstart . --ignore tests/ scrap/ examples/
```

The same data, for machines: build_info.json (schema version 1).


