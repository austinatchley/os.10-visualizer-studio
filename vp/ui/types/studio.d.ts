// Ambient types for the studio frontend (vp/ui/static/**/*.js), checked by `tsc`.
// Dev-only: nothing here is served or emitted.
//
// API shapes come from api.d.ts, which is GENERATED from the Pydantic models in
// vp/ui/models.py (`python scripts/gen_api_types.py`). Don't hand-edit API types
// here: change the model, regenerate, and let `tsc` flag every stale use.

// --- API (aliases of generated schemas) ----------------------------------------

type Schemas = import("./api").components["schemas"];

type BootData = Schemas["BootData"];
type StyleFieldSpec = Schemas["StyleFieldSpec"];
type TrackSummary = Schemas["TrackSummary"];
type TrackError = Schemas["TrackError"];
type CreatedTrack = Schemas["CreatedTrack"];
type TrackDetail = Schemas["TrackDetail"];
type ImagesAdded = Schemas["ImagesAdded"];
type ImagesRemoved = Schemas["ImagesRemoved"];
type ImageOrder = Schemas["ImageOrder"];
type Hook = Schemas["Hook"];
type MetadataResult = Schemas["MetadataResult"];
type StyleSaveResult = Schemas["StyleSaveResult"];
type PreviewResult = Schemas["PreviewResult"];
type JobCreated = Schemas["JobCreated"];
type JobSummary = Schemas["JobSummary"];
type MediaState = Schemas["MediaState"];
type MediaItem = Schemas["MediaItem"];
type JobStatus = JobSummary["status"];
type PostKit = Schemas["PostKit"];

/** A /api/tracks entry; `error` is only set on entries that failed to load. */
type TrackListEntry = (TrackSummary & { error?: undefined }) | TrackError;

// --- Client-side style model ----------------------------------------------------

type StyleValue = string | number | boolean | null;
/**
 * The editor's working style. Looser than the generated `Style` because controls
 * are built from /api/boot `fields` and index it by key; the server validates it.
 */
type Style = Record<string, StyleValue>;

// --- Desktop bridge (#121) ------------------------------------------------------

/** Every DesktopApi call resolves to this; failures carry `error`, never throw. */
interface DesktopResult {
  ok: boolean;
  error?: string;
  cancelled?: boolean;
  changed?: boolean;
  tracks?: string;
  out?: string;
  path?: string;
}

/** `vp/desktop.py` DesktopApi, injected by pywebview as `window.pywebview.api`. */
interface DesktopApi {
  folders(): Promise<DesktopResult>;
  choose_folder(kind: "tracks" | "out"): Promise<DesktopResult>;
  reveal(target: string): Promise<DesktopResult>;
}

interface Window {
  /** Only set inside the desktop app; a browser never has it. */
  pywebview?: { api: DesktopApi };
}

/** The fields of the studio store (core/store.js) that `store.set()` assigns. */
interface StudioState {
  boot: BootData;
  desktop: DesktopApi | null;
  folders: DesktopResult | null;
  tracks: TrackListEntry[] | null;
  current: TrackDetail | null;
  model: Style;
  post: PostKit | undefined;
  postFill: number;
  jobs: JobSummary[];
  previews: Record<string, string>;
  status: { text: string; busy: boolean };
  modalOpen: boolean;
}
