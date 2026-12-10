from typing import Literal, NotRequired, TypedDict

MomentCategory = Literal[
    "comedy_rage",
    "education",
    "debate_hottake",
    "hype_climax",
    "storytelling",
    "quotable",
]

ContentType = Literal[
    "talking_head",
    "podcast",
    "gaming",
    "tutorial",
    "reaction",
    "cinematic",
    "general",
]

LayoutMode = Literal[
    "solo_face_track",
    "podcast_split",
    "podcast_auto_switch",
    "gaming_webcam",
    "blur_fill",
]

SubtitlePreset = Literal[
    "bold_viral",
    "clean_editorial",
    "minimal_cinematic",
]

VideoColorTheme = Literal[
    "warm_studio",
    "cool_studio",
    "bright_daylight",
    "neutral_dark",
]

WordEmphasis = Literal["none", "highlight", "alert"]


class Word(TypedDict):
    start: float
    end: float
    word: str
    emphasis: NotRequired[WordEmphasis]


class Moment(TypedDict):
    start: float
    end: float
    title: str
    score: float
    summary: NotRequired[str]
    category: NotRequired[MomentCategory]
    hook_text: NotRequired[str]
    social_caption: NotRequired[str]
    hook_score: NotRequired[int]
    pacing_score: NotRequired[int]
    value_score: NotRequired[int]
    reasoning: NotRequired[str]
    content_type: NotRequired[ContentType]
    recommended_layout: NotRequired[LayoutMode]
    recommended_preset: NotRequired[SubtitlePreset]
    emphasis_keywords: NotRequired[list[str]]
    punch_in_offsets: NotRequired[list[float]]
