# Originsdocus Style Guide

This document describes the visual style observed in the @originsdocus documentary channel.
It is used to calibrate the NEURO Documentary AI system's rendering pipeline.

## Channel Overview

- **Channel**: @originsdocus
- **Content**: Historical documentaries with a "case file" aesthetic
- **Reference videos**:
  - [JDf0nW49_44](https://www.youtube.com/watch?v=JDf0nW49_44) (main reference)
  - [3kV5Vcu5ofg](https://www.youtube.com/watch?v=3kV5Vcu5ofg) (second reference)

## Visual Style

### Color Grade
- **Saturation**: 0.0 (completely monochrome/black and white)
- **Contrast**: 1.0 (standard contrast)
- **Grain**: 1.0 (visible film grain)
- **Vignette**: 1.0 (subtle edge darkening)
- **Accent color**: None (pure monochrome)

### Ground/Background
- **Dark ground share**: 80.7% of screen time
- **Light ground share**: 14.3% of screen time (maps, globes, documents)
- **Mid ground share**: 5.0% of screen time

### Composition
- **Framing**: 80% centered, 10% offset, 10% rule of thirds
- **Subject position**: Center (x=0.486, y=0.524)
- **Detail level**: Moderate (50% moderate, 37% sparse, 13% dense)
- **Label/callout presence**: 46% of shots have corner labels

### Editing Rhythm
- **Shots per minute**: 10.4
- **Median shot duration**: 5.0 seconds
- **Shot duration range**: 1.0-10.0 seconds (10th-90th percentile)
- **Transitions**: 100% hard cuts (no dissolves, wipes, or effects)

### Camera Movement
- Not observable at 1fps sample rate (likely subtle push-ins and drifts)

## Typography

### Captions
- **Burn-in**: Yes (captions are always visible)
- **Position**: Bottom center (y=0.898 of frame height)
- **Size**: 0.046 of frame height (line height)
- **Max words per caption**: 4
- **Case**: Sentence case
- **Weight**: Regular (not bold)
- **Box**: None (no background box)
- **Color**: White (244, 244, 240)

### On-screen Text Categories
- **Subtitles**: 32 events (71% of text)
- **Annotations**: 8 events (18% of text)
- **Title cards**: 5 events (11% of text)

## Motion Graphics

### Document Treatment
- Documents appear with a highlighter sweep effect
- Key passages are marked with a yellow/amber highlighter
- Pages rise into frame with a subtle push-in
- Camera follows the highlighted passage

### Map/Geography
- Light-ground maps with dark landmasses
- Glowing routes drawn between places
- Pulsing pins on locations
- Typewriter-style place labels

### Data Visualization
- Isometric 3D bar charts
- Counters that animate from 0 to target value
- Timelines with event markers
- Split-flap date cards

### Photo Treatment
- Black and white duotone prints
- Framed prints dealt onto a table
- Parallax depth with blurred background plates
- Dust particles floating in the foreground

### Text Effects
- Typewriter text with cursor
- Word-by-word reveal for statements
- Highlighter box behind key phrases
- Red underline for emphasis

## Sound Design (House Defaults)

- **Loudness target**: -14 LUFS
- **True peak**: -1.0 dBTP
- **Music under narration**: -22 dB
- **Music exposed**: -14 dB
- **SFX on cuts**: 50% of cuts have sound effects
- **Silence before chapter**: 0.4 seconds
- **Narration speed**: 145 words per minute

## Editorial Principles

### Pacing
- **Beats per minute**: 10.4
- **Chapter cards**: Yes (large numerals with chapter titles)
- **Light scenes for**: Maps, globes, documents

### Visual Hierarchy
1. **Primary**: Subject/figure (center of frame)
2. **Secondary**: Labels/callouts (corner positions)
3. **Tertiary**: Captions (bottom center)
4. **Background**: Dust particles, vignette, grain

### Transition Logic
- **Hard cuts**: 100% of transitions
- **No dissolves**: Scenes cut directly to each other
- **Rhythm**: Consistent 5-second beats with occasional1-2 second punctuation

## Implementation Notes

### What the Renderer Does
1. Renders each scene as a series of 3-5 second beats
2. Applies monochrome grade with film grain
3. Adds vignette and dust particles
4. Renders motion graphics (documents, maps, data)
5. Applies camera moves (push-in, drift, pull)
6. Burns in captions at the bottom
7. Adds corner labels/callouts where applicable

### What the Renderer Does NOT Do
- No color accents (pure monochrome)
- No dissolves or wipes (hard cuts only)
- No complex camera movements (subtle only)
- No3D rendering (2D motion graphics only)

## Calibration Checklist

When calibrating a new reference video, check:

- [ ] Color saturation matches (0.0 for monochrome)
- [ ] Ground share matches (dark/light/mid percentages)
- [ ] Shot rhythm matches (shots per minute, median duration)
- [ ] Transition style matches (hard cuts vs dissolves)
- [ ] Caption position and size match
- [ ] Motion graphics style matches (documents, maps, data)
- [ ] Camera movement style matches (subtle vs dramatic)
- [ ] Sound design matches (loudness, SFX placement)

## Sources

- Analysis of JDf0nW49_44 (0-300s interval)
- Contact sheets: 300 frames at 1fps
- Style profile: `originsdocus-reference.yaml`
- Analysis artifacts: `docs/reference/originsdocus-0-300/`
