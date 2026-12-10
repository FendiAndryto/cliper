from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class ProjectStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"


class JobStage(StrEnum):
    QUEUED = "queued"
    DOWNLOAD = "download"
    TRANSCRIBE = "transcribe"
    ANALYZE = "analyze"
    RENDER = "render"
    READY = "ready"


class TimeRange(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)

    @model_validator(mode="after")
    def check_range(self):
        if self.end <= self.start:
            raise ValueError("end must be after start")
        return self


class HookOverlay(BaseModel):
    enabled: bool
    text: str
    duration_sec: float = Field(ge=0)


class ViralScore(BaseModel):
    overall: int = Field(ge=0, le=100)
    hook: int | None = Field(default=None, ge=0, le=100)
    pacing: int | None = Field(default=None, ge=0, le=100)
    value_or_emotion: int | None = Field(default=None, ge=0, le=100)
    reasoning: str | None = None


class CropKeyframe(BaseModel):
    t: float = Field(ge=0)
    cx: float = Field(ge=0, le=1)
    cy: float = Field(ge=0, le=1)
    scale: float = Field(gt=0)


class ClipLayout(BaseModel):
    mode: Literal["solo_face_track", "podcast_split", "podcast_auto_switch", "gaming_webcam", "blur_fill"]
    crop_keyframes: list[CropKeyframe]
    split_regions: list[dict] | None = None
    split_windows: list[TimeRange] | None = None


class ClipPacing(BaseModel):
    jump_cut_enabled: bool
    min_silence_sec: float = Field(ge=0)
    keep_segments: list[TimeRange]
    punch_in_moments: list[float]


class CaptionWord(TimeRange):
    word: str = Field(min_length=1)
    emphasis: str = Field(min_length=1)


class ClipCaptions(BaseModel):
    preset: Literal["bold_viral", "clean_editorial", "minimal_cinematic"]
    safe_zone: str = Field(min_length=1)
    words: list[CaptionWord]
    color_theme: Literal["warm_studio", "cool_studio", "bright_daylight", "neutral_dark"] = "neutral_dark"


SfxName = Literal["whoosh", "pop", "ding", "riser"]


class SfxCue(BaseModel):
    t: float = Field(ge=0)
    name: SfxName = "whoosh"
    volume: float = Field(default=0.35, ge=0.0, le=1.0)


class ClipAudio(BaseModel):
    normalize_lufs: float | None = None
    voice_clarity: bool
    voice_volume: float = Field(default=1.0, ge=0.0, le=2.0)
    bgm_track: str | None = None
    bgm_volume: float = Field(default=0.14, ge=0.0, le=1.0)
    bgm_ducking: bool = True
    sfx_enabled: bool = False
    sfx_volume: float = Field(default=0.32, ge=0.0, le=1.0)
    sfx_cues: list[SfxCue] = Field(default_factory=list)


WatermarkPosition = Literal["top_center", "anti_theft"]


class ClipBranding(BaseModel):
    watermark_text: str | None = None
    watermark_position: WatermarkPosition = "top_center"
    source_credit_text: str | None = None


class ClipEditPlan(BaseModel):
    clip_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_start: float = Field(ge=0)
    source_end: float = Field(ge=0)
    title: str = Field(min_length=1)
    category: str | None = None
    social_caption: str | None = None
    hook_overlay: HookOverlay
    viral_score: ViralScore
    content_type: str = Field(min_length=1)
    layout: ClipLayout
    pacing: ClipPacing
    captions: ClipCaptions
    audio: ClipAudio
    branding: ClipBranding | None = None

    @model_validator(mode="after")
    def check_source_range(self):
        if self.source_end <= self.source_start:
            raise ValueError("source_end must be after source_start")
        return self


TranscriptionProvider = Literal["local_whisper", "groq"]
PodcastLayoutPref = Literal["auto", "podcast_auto_switch", "podcast_split"]
RenderEngine = Literal["ffmpeg", "remotion"]


class AppSettings(BaseModel):
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-2.5-flash"
    transcription_provider: TranscriptionProvider = "local_whisper"
    groq_api_key: SecretStr | None = None
    brand_watermark: str | None = None
    watermark_position: WatermarkPosition = "top_center"
    show_source_credit: bool = True
    default_podcast_layout: PodcastLayoutPref = "auto"
    default_bgm_track: str | None = None
    default_bgm_volume: float = Field(default=0.14, ge=0.0, le=1.0)
    default_bgm_ducking: bool = True
    default_sfx_enabled: bool = False
    default_sfx_volume: float = Field(default=0.32, ge=0.0, le=1.0)
    render_engine: RenderEngine = "ffmpeg"


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    transcription_provider: TranscriptionProvider | None = None
    groq_api_key: SecretStr | None = None
    brand_watermark: str | None = Field(default=None, max_length=60)
    watermark_position: WatermarkPosition | None = None
    show_source_credit: bool | None = None
    default_podcast_layout: PodcastLayoutPref | None = None
    default_bgm_track: str | None = Field(default=None, max_length=120)
    default_bgm_volume: float | None = Field(default=None, ge=0.0, le=1.0)
    default_bgm_ducking: bool | None = None
    default_sfx_enabled: bool | None = None
    default_sfx_volume: float | None = Field(default=None, ge=0.0, le=1.0)
    render_engine: RenderEngine | None = None

    @field_validator("gemini_model")
    @classmethod
    def check_model(cls, value: str | None) -> str:
        if not value or not value.strip():
            raise ValueError("Gemini model is required")
        return value.strip()

    @field_validator("transcription_provider")
    @classmethod
    def check_provider(cls, value: TranscriptionProvider | None) -> TranscriptionProvider:
        if value is None:
            raise ValueError("Transcription provider is required")
        return value

    @field_validator("brand_watermark", "default_bgm_track")
    @classmethod
    def clean_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None

    @field_validator("watermark_position")
    @classmethod
    def check_watermark_position(cls, value: WatermarkPosition | None) -> WatermarkPosition:
        if value is None:
            raise ValueError("Watermark position is required")
        return value

    @field_validator("default_podcast_layout")
    @classmethod
    def check_podcast_layout(cls, value: PodcastLayoutPref | None) -> PodcastLayoutPref:
        if value is None:
            raise ValueError("Podcast layout preference cannot be null")
        return value

    @field_validator("render_engine")
    @classmethod
    def check_render_engine(cls, value: RenderEngine | None) -> RenderEngine:
        if value is None:
            raise ValueError("Render engine cannot be null")
        return value

    @field_validator("show_source_credit", "default_bgm_ducking", "default_sfx_enabled")
    @classmethod
    def check_bool_setting(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("Boolean setting cannot be null")
        return value


class SettingsStatus(BaseModel):
    gemini_configured: bool
    gemini_api_key_masked: str | None
    gemini_model: str
    transcription_provider: TranscriptionProvider
    groq_configured: bool
    groq_api_key_masked: str | None
    brand_watermark: str | None = None
    watermark_position: WatermarkPosition = "top_center"
    show_source_credit: bool = True
    default_podcast_layout: PodcastLayoutPref = "auto"
    default_bgm_track: str | None = None
    default_bgm_volume: float = 0.14
    default_bgm_ducking: bool = True
    default_sfx_enabled: bool = False
    default_sfx_volume: float = 0.32
    render_engine: RenderEngine = "ffmpeg"

    @classmethod
    def from_settings(cls, settings: AppSettings) -> "SettingsStatus":
        gemini_configured = bool(settings.gemini_api_key)
        groq_configured = bool(settings.groq_api_key)
        return cls(
            gemini_configured=gemini_configured,
            gemini_api_key_masked="••••••••" if gemini_configured else None,
            gemini_model=settings.gemini_model,
            transcription_provider=settings.transcription_provider,
            groq_configured=groq_configured,
            groq_api_key_masked="••••••••" if groq_configured else None,
            brand_watermark=settings.brand_watermark,
            watermark_position=settings.watermark_position,
            show_source_credit=settings.show_source_credit,
            default_podcast_layout=settings.default_podcast_layout,
            default_bgm_track=settings.default_bgm_track,
            default_bgm_volume=settings.default_bgm_volume,
            default_bgm_ducking=settings.default_bgm_ducking,
            default_sfx_enabled=settings.default_sfx_enabled,
            default_sfx_volume=settings.default_sfx_volume,
            render_engine=settings.render_engine,
        )
