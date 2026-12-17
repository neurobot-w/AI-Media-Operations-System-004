# Reference style bible: originsdocus-reference (v1)

Input: contact_sheets, 300 s, 300 frames measured.

## Editing rhythm
- 52 shots, 10.4 per minute.
- Shot length: median 5.0 s, 10th-90th percentile 1.0-10.0 s (resolution 1.0 s).
- Transitions: {'cut': 51}.
- Beat timing used by the renderer: {'min_beat': 1.2, 'target_beat': 5.0, 'max_beat': 8.0} *(observed)*

## Picture
- Monochrome share of shots: 100%; mean saturation 0.0012. Renderer saturation 0.0 *(observed)*.
- Ground: share of time {'dark': 0.807, 'light': 0.143, 'mid': 0.05}; light scenes at 34.00s (S0009), 89.00s (S0016), 96.00s (S0019), 97.00s (S0020).
- Framing: {'centered': 42, 'offset': 5, 'rule_of_thirds': 5}; subject centre at x=0.486, y=0.524.
- Corner labels/callouts in 46% of shots *(observed)*.
- Camera: {'not_observable_at_sample_rate': 52}.

## Captions and on-screen text
- 45 text events; categories {'title_card': 5, 'subtitle': 32, 'annotation': 8}.
- Captions on screen 95% of the time, bottom edge at 0.898 of frame height, line height 0.046, median 5.0 s each.
- Renderer captions: {'burn_in': True, 'position_y': 0.898, 'size': 0.046, 'max_words': 4, 'case': 'sentence', 'weight': 'regular', 'box': 'none', 'colour': [244, 244, 240]} *(observed)*
- Examples: 3.00s 'a'; 221.00s 'Oe'; 259.00s 'Ow'.

## Sound
- Not observed (the input had no audio). The audio plan uses house defaults.

## Limitations
- Only one frame per second is available, so native frames, sub-second transitions and camera motion are not observable.
- No audio: narration, music and sound design are not measured.
- Shot boundaries are accurate to the one-second sample step.
