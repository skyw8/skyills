---
name: scientific-schematics
description: Design, prompt, visually review, and iteratively refine publication-ready scientific schematics and diagrams with any image-generation model (e.g., GPT Image, Nano Banana, built-in image tools, or manual web UIs). Use for method overviews, neural network architectures, system diagrams, flowcharts, and biological pathways.
---

# Scientific Schematics and Diagrams

Workflow and design standards for creating publication-ready scientific schematics with any image-generation model.

## When to Use vs. When to Switch Tools

**Use this skill for:**
- Paper overview / Figure 1 conceptual diagrams and method pipelines
- Neural network and model architectures (Transformers, diffusion, multimodal stacks)
- System architectures, data flows, and algorithm workflows
- Study design flowcharts (CONSORT, PRISMA drafts)
- Biological pathways, molecular mechanisms, and conceptual frameworks
- Academic posters and presentation schematics

**Switch tools when:**
- **Quantitative data plots** (curves, bars, distributions, heatmaps, error bars): use code-based plotting (`Matplotlib`, `Seaborn`, `Plotly`, or `scientific-visualization`).
- **Camera-ready strict vector submission** (venue requires editable PDF/EPS/SVG paths or CMYK): use this skill to draft layout and visual structure quickly, then redraw in Illustrator, Inkscape, Figma, TikZ, or Draw.io.

---

## Core 4-Step Workflow

```text
1. Lock Scientific Spec  ->  2. Assemble Structured Prompt  ->  3. Generate (Any Model)
                                                                       |
                                                                       v
      Done / Final Check  <--  Pass?  <--  4. Visual Review (5-Dim Rubric)
                                 |
                           No (max 2-3 rounds)
                                 |
                   +-------------+-------------+
                   |                           |
         Layout good, local bugs      Layout/hierarchy broken
                   |                           |
           Image-to-Image Edit       Rewrite Prompt & Regenerate
```

### Step 1: Lock the Scientific Spec

Extract and confirm six concrete items from the manuscript or user before writing a prompt—never leave numbers, component names, or mechanisms for the image model to guess:

1. **Diagram type:** Architecture, pipeline, flowchart, pathway, or system block diagram.
2. **Exact components & verbatim labels:** Short, exact strings for every node and group (including counts/units from source data). Keep box text concise (2–5 words per line) to minimize spelling errors.
3. **Spatial layout & aspect ratio:**
   - Reading flow: left-to-right (pipelines/architectures), top-to-bottom (flowcharts/hierarchies), or multi-panel (`A`, `B`, `C`).
   - Match manuscript column width:
     - Two-column full-width figure: `16:9` or `2:1`
     - Single-column figure: `4:3` or `1:1`
     - Vertical flowchart: `3:4` or `2:3`
4. **Connections & arrow semantics:** Enumerate every `Source -> Target` edge, line style (solid = main flow, dashed = skip/gradient/auxiliary), and edge label.
5. **Color-to-function mapping:** Limit to 3–5 purposeful colors (prefer the Okabe-Ito colorblind-safe palette) paired with shape or line-style redundancy.
6. **Target document type:** Pick the quality threshold below.

| Document Type | Threshold | Typical Use |
|---------------|-----------|-------------|
| `journal` | 8.5 / 10 | Peer-reviewed journals (Nature, Science, IEEE, etc.) |
| `conference` | 8.0 / 10 | Conference papers (NeurIPS, ICML, ICLR, CVPR, ACL) |
| `thesis` / `grant` | 8.0 / 10 | Dissertations, grant proposals |
| `preprint` / `report` | 7.5 / 10 | arXiv, bioRxiv, technical reports (default) |
| `poster` | 7.0 / 10 | Academic posters |
| `presentation` | 6.5 / 10 | Slides, talks |

---

### Step 2: Assemble a Structured Prompt

Build the prompt from six explicit blocks (full boilerplate and worked examples in [references/prompt_and_review.md](references/prompt_and_review.md)):

1. **Style & Canvas:** Flat 2D publication-ready schematic on a pure white background (`#FFFFFF`), crisp vector-style lines, clean sans-serif typography, no gradients/textures/3D effects.
2. **Layout & Aspect Ratio:** Explicit flow direction, zone breakdown (left/center/right or top/middle/bottom), alignment, and generous whitespace.
3. **Components & Quoted Labels:** Group components by zone; wrap exact required text in `"double quotes"`.
4. **Connections:** Explicitly state each arrow (`"Box A" -> "Box B" labeled "Attention"`), including solid vs. dashed styles.
5. **Color & Accessibility:** Specify the functional color key (pale Okabe-Ito fills, dark matching borders, black text for high contrast and grayscale readability).
6. **Negative Constraints:** Forbid `"Figure 1:"`, outer titles/captions, decorative icons, overlapping text, and tiny labels.

**High-leverage prompting habits:**
- **Quote exact text** and keep labels short; define abbreviations in the manuscript caption rather than inside boxes.
- **Specify geometry, not vibes:** Write `"vertical flow, one stage per row, generous vertical gaps"` instead of `"clean layout"`.
- **Name every edge:** Write `"dashed arrow from Encoder output to Decoder Cross-Attention"` instead of `"connect encoder and decoder"`.
- **Use pale fills + dark borders + black text** so labels stay legible when shrunk to column width or printed in grayscale.

---

### Step 3: Generate

- **If an image-generation tool/subagent is available:** Invoke it with the structured prompt and target aspect ratio. Save drafts with version suffixes (`figures/<name>_v1.png`, `figures/<name>_v2.png`) and copy the accepted version to `figures/<name>.png`.
- **If no image tool is available:** Output the complete, copy-paste-ready prompt and recommended aspect ratio for the user to generate externally, then inspect the returned image in Step 4.

---

### Step 4: Visual Review & Targeted Iteration

Inspect the generated image directly and score it on five criteria (0–2 points each, 10 points total; full template in [references/prompt_and_review.md](references/prompt_and_review.md)):

1. **Scientific Accuracy (0–2):** Correct concepts, counts, notation, and topology; no invented blocks or reversed arrows.
2. **Clarity & Readability (0–2):** Immediately scannable hierarchy; legible at final print column width.
3. **Label Quality & Spelling (0–2):** Complete, consistent labels with **zero spelling errors** (check every word letter-by-letter).
4. **Layout & Composition (0–2):** Logical flow, clean alignment, balanced whitespace, no overlaps or floating arrows.
5. **Professional Appearance (0–2):** Crisp lines, publication-grade color/contrast, no baked-in `"Figure 1:"` or artifacts.

**Iteration strategy (cap at 2–3 rounds):**
- **`SCORE >= threshold` with no scientific or spelling defects** → Stop and run the final check.
- **Localized defects (layout is solid, only misspelled text, 1–2 wrong arrows, baked-in title, or minor contrast issue):** Use **Image-to-Image Edit** on `_v1.png` — explicitly keep overall layout and style identical and list only the surgical fixes.
- **Structural defects (crowded boxes, broken flow, missing module, severe overlaps):** **Regenerate from scratch** with simplified hierarchy, fewer boxes per row, and stricter spatial rules.

---

## Common Failure Modes & Prompt Fixes

| Failure Mode | Likely Cause | Fix (Edit or Reprompt) |
|---|---|---|
| **Misspelled / garbled labels** | Labels too long, too small, or unquoted | Shorten to 2–4 words, wrap in `"quotes"`, ask for larger sans-serif font, or patch via Image Edit |
| **Overlapping text / crowded boxes** | Too many components in one frame | Specify explicit grid/rows (`"3 horizontal stages with wide margins"`), cut secondary detail, or split into Panels A and B |
| **Arrows miss targets or invert flow** | Vague connection wording | Enumerate each edge explicitly (`"solid black arrow from X right edge to Y left edge"`) |
| **Invented modules or wrong counts** | Missing source details in prompt | List every component and exact count verbatim; forbid adding extra blocks |
| **`"Figure 1:"` or caption baked in** | Training bias for paper figures | Add `"NO title, NO 'Figure 1:', NO caption text"` or edit/crop it out |
| **Low contrast / muddy grayscale** | Saturated dark fills or rainbow colors | Use white canvas, pale Okabe-Ito fills (`#E69F00`, `#56B4E9`, `#009E73`, `#0072B2`), dark borders, black text |

---

## Final Verification Checklist

**Content & Spelling**
- [ ] Every label, Greek symbol, and subscript verified letter-by-letter
- [ ] Every arrow starts/ends cleanly on the right target with the right direction
- [ ] All counts, units, and mechanisms match manuscript text and tables
- [ ] No `"Figure 1:"` or unintended caption baked into the image

**Visual & Publication Fit**
- [ ] Legible when zoomed out to actual manuscript column width
- [ ] Colorblind-safe palette with redundant encoding (shape/line style + color)
- [ ] Still interpretable in grayscale
- [ ] Style matches other figures in the manuscript; effective resolution `pixels / print_inches >= 300`
- [ ] Included via `\includegraphics{}` with a thorough caption defining all abbreviations

---

## References

- **[references/prompt_and_review.md](references/prompt_and_review.md)** — Reusable prompt boilerplate, cross-model tips, 5-dimension review rubric, Image-Edit vs. Regeneration templates, and 5 worked prompt examples.
- **[references/best_practices.md](references/best_practices.md)** — Publication standards (formats, DPI calculation, typography, line weights), Okabe-Ito & ColorBrewer palettes, contrast & grayscale guidelines, common pitfalls, and journal links.
