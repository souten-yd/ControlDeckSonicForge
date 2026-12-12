import type { IconName } from "@forge/kit";

export type View = "create" | "library" | "activity" | "settings";
export type PurposeId = "speak" | "voices" | "transcribe" | "sfx" | "music" | "meeting" | "chat" | "batch" | "pipeline";

/** 作る画面の入口。普段は目的ごとの 6 つ。残りは実験的・一括向けなのでエキスパートで開く。
 *  会議は「録って文字にして議事録をもらう」ふだん使いの機能なので、エキスパートに閉じ込めない。 */
export const PURPOSES: { id: PurposeId; icon: IconName; expert?: boolean; capability?: string }[] = [
  { id: "speak", icon: "speak", capability: "speech.tts.synthesize" },
  { id: "voices", icon: "voice", capability: "speech.tts.synthesize" },
  { id: "transcribe", icon: "transcribe", capability: "speech.asr.transcribe" },
  { id: "meeting", icon: "meeting", capability: "speech.asr.transcribe" },
  { id: "sfx", icon: "sfx", capability: "audio.sfx.generate" },
  { id: "music", icon: "music", capability: "music.generate" },
  { id: "chat", icon: "chat", expert: true, capability: "speech.asr.transcribe" },
  { id: "batch", icon: "batch", expert: true, capability: "speech.localization.batch" },
  { id: "pipeline", icon: "pipeline", expert: true },
];
export const isPurpose = (value: string): value is PurposeId => PURPOSES.some((item) => item.id === value);

export const CAPABILITY_COMPONENT: Record<string, string> = {
  "speech.tts.synthesize": "speech-essentials",
  "speech.asr.transcribe": "speech-essentials",
  "speech.localization.batch": "speech-essentials",
  "audio.sfx.generate": "game-audio",
  "audio.ambience.generate": "game-audio",
  "music.generate": "music",
};

/* 効果音の長さ。サーバーの契約は 2〜120 秒（schemas.py の DURATION_LIMITS）。
   2 秒未満は受け付けても使える音にならない（実測）ので、画面でも 2 秒から。 */
export const SFX_MIN_SEC = 2;
export const SFX_MAX_SEC = 120;
/* MOSS-SoundEffect v2.0 の長さは 0.5〜30 秒（サーバーが engine ごとに範囲外を断る）。 */
export const MOSS_MIN_SEC = 0.5;
export const MOSS_MAX_SEC = 30;
export const MUSIC_MIN_SEC = 1;
export const MUSIC_MAX_SEC = 600;

/* 音の種類ごとの既定。descriptor は利用者が書いた説明の言語に合わせて足す。 */
export const SFX_KINDS = [
  { id: "custom", task: "audio.sfx.generate", seconds: 3, ja: "", en: "" },
  { id: "ui", task: "audio.sfx.generate", seconds: 2, ja: "短く清潔なユーザーインターフェース操作音", en: "short clean user interface sound" },
  { id: "impact", task: "audio.sfx.generate", seconds: 2, ja: "力強い打撃音、立ち上がりが速く余韻が短い", en: "strong impact hit with a fast attack and short tail" },
  { id: "mechanical", task: "audio.sfx.generate", seconds: 3, ja: "機械的な動作音、金属とモーターの質感", en: "mechanical actuation with metal and motor texture" },
  { id: "magic", task: "audio.sfx.generate", seconds: 3, ja: "魔法・SF的な効果音、きらめきと唸り", en: "magical sci-fi effect with shimmer and drone" },
  { id: "foley", task: "audio.sfx.generate", seconds: 2, ja: "生活音・足音のような現実的なフォーリー", en: "realistic foley such as footsteps and handling" },
  { id: "ambience", task: "audio.ambience.generate", seconds: 10, ja: "途切れず続く環境音、背景として自然に馴染む", en: "continuous background ambience that loops naturally" },
] as const;

export const MUSIC_MOODS = [
  { id: "auto", ja: "", en: "" },
  { id: "calm", ja: "静かで落ち着いた雰囲気", en: "calm and quiet mood" },
  { id: "energetic", ja: "明るく元気で前向きな雰囲気", en: "bright energetic upbeat mood" },
  { id: "tense", ja: "緊張感のある張り詰めた雰囲気", en: "tense suspenseful mood" },
  { id: "epic", ja: "壮大で厚みのある雰囲気", en: "epic cinematic mood" },
  { id: "retro", ja: "レトロなチップチューン風", en: "retro chiptune style" },
] as const;

/* 歌詞を書き始めるためのひな形。節の目印（[verse] / [chorus]）が入っていると ACE-Step の構成が安定する。 */
export const LYRIC_PRESETS = [
  { id: "chorus", ja: "[chorus]\nここにサビの歌詞\nもう一行", en: "[chorus]\nyour chorus line here\none more line" },
  { id: "verseChorus", ja: "[verse]\nここにAメロの歌詞\nもう一行\n[chorus]\nここにサビの歌詞\nもう一行", en: "[verse]\nyour verse line here\none more line\n[chorus]\nyour chorus line here\none more line" },
  { id: "loop", ja: "[chorus]\n短く繰り返す一行", en: "[chorus]\none short repeating line" },
] as const;

export const VOCAL_LANGUAGES = [
  { id: "auto" }, { id: "ja" }, { id: "en" },
  { id: "zh", text: "中文" }, { id: "ko", text: "한국어" }, { id: "es", text: "Español" },
  { id: "fr", text: "Français" }, { id: "de", text: "Deutsch" }, { id: "it", text: "Italiano" },
  { id: "pt", text: "Português" }, { id: "ru", text: "Русский" },
];

export const SPEECH_STYLES = [
  { id: "auto", instruction: "" },
  { id: "gentle", instruction: "Speak gently and warmly at a calm, unhurried pace." },
  { id: "bright", instruction: "Speak brightly and energetically, with a lively rhythm." },
  { id: "calm", instruction: "Speak calmly and quietly, with a low and steady tone." },
  { id: "narration", instruction: "Read as a clear, neutral narration with even pacing." },
] as const;

export const LANGUAGES = ["auto", "ja", "en"] as const;
export const QUALITIES = ["fast", "balanced", "quality"] as const;
export const BUILT_IN_SPEAKERS = [
  { id: "Ono_Anna", label: "Ono Anna（日本語）" },
  { id: "Ryan", label: "Ryan（English）" },
];

export const QWEN_ENGINE = "tts.qwen3";
export const GPT_SOVITS_ENGINE = "tts.gpt-sovits";
export const IRODORI_ENGINE = "tts.irodori";
export const STABLE_AUDIO_SFX_ENGINE = "audio.stable-audio-3";
export const MOSS_SFX_ENGINE = "audio.moss-sfx";
export const MOSS_SFX_COMPONENT = "sfx-moss";
/* 音楽の engine。既定は ACE-Step のまま。ACE Music v1 Flash は選んだときだけ使う。 */
export const ACE_STEP_ENGINE = "music.ace-step-1.5";
export const ACEMUSIC_ENGINE = "music.acemusic-v1-flash";
export const ACEMUSIC_COMPONENT = "music-acemusic";
/* ACE Music v1 Flash の出所（ライセンス第 3 節）。使う画面に "ACE Music" をこの URL へのリンクで出す。 */
export const ACEMUSIC_SITE = "https://acemusic.ai";
export const ACEMUSIC_MODEL_URL = "https://huggingface.co/ACE-Music/ACE-Music-V1-Flash";
export const ACEMUSIC_TERMS = "acemusic-v1-flash-community-license";
export const IRODORI_COMPONENT = "tts-irodori";
export const GPT_SOVITS_BASE_MODEL = "lj1995/GPT-SoVITS";

export const SETUP_COMPONENTS: { id: string; profile: string | null; expert?: boolean }[] = [
  { id: "speech-essentials", profile: "speech-essentials" },
  { id: "game-audio", profile: "game-audio" },
  { id: "music", profile: "music" },
  { id: "speech-check", profile: "speech-check" },
  { id: "gpt-sovits", profile: "gpt-sovits", expert: true },
  { id: "music-acemusic", profile: "music-acemusic", expert: true },
  { id: "sfx-moss", profile: "sfx-moss", expert: true },
  { id: "tts-irodori", profile: "tts-irodori", expert: true },
  { id: "core", profile: null, expert: true },
];
export const SETUP_PROFILES = ["speech-essentials", "gpt-sovits", "sfx-moss", "tts-irodori", "speech-check", "hq-audio", "game-audio", "music", "music-acemusic", "full-studio", "cpu-essentials"];
export const STABILITY_TERMS = "stability-ai-community-license";

export const PIPELINE_PRESETS = [
  { id: "dub", input: "audio_upload", delivery: "asset", stages: [{ id: "asr", kind: "speech.asr" }, { id: "translate", kind: "host.ai.text" }, { id: "tts", kind: "speech.tts" }] },
  { id: "transcribe", input: "audio_upload", delivery: "text", stages: [{ id: "asr", kind: "speech.asr" }] },
  { id: "speak", input: "text", delivery: "asset", stages: [{ id: "tts", kind: "speech.tts" }] },
  { id: "summary", input: "audio_upload", delivery: "text", stages: [{ id: "asr", kind: "speech.asr" }, { id: "summarize", kind: "host.ai.text" }] },
] as const;
/* 段が受け取れる型。サーバーの _STAGE_TYPES と同じ並び。ずれたときはサーバーが最終的に弾く。 */
export const STAGE_INPUT_TYPE: Record<string, "audio" | "text"> = {
  "speech.asr": "audio", "host.ai.text": "text", "speech.tts": "text", "audio.sfx": "text", "music.generate": "text", "audio.process": "audio",
};

export const LIBRARY_FILTERS = [
  { id: "all", query: "" },
  { id: "speech", query: "speech.tts.synthesize" },
  { id: "sfx", query: "audio." },
  { id: "music", query: "music.generate" },
] as const;
export const LIBRARY_PAGE_SIZE = 20;
export const DOWNLOAD_MAX = 100;
export const DELETE_MAX = 200;
