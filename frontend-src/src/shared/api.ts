// What the integration's WebSocket command `petlibro_mqtt/recordings`
// returns (custom_components/petlibro_mqtt/recordings_api.py).

export interface PetRef {
  id: number;
  name: string;
}

/** One recorded visit, with signed URLs. */
export interface Recording {
  id: string;
  device_id: string;
  device: string;
  /** Local day, YYYY-MM-DD. */
  day: string;
  /** ISO time the video starts. */
  start: string | null;
  duration?: number | null;
  trigger?: "visit" | "manual" | "interrupted" | string | null;
  lead_in?: number | null;
  detections: string[];
  /** The pets the device gave the visit to (PET_POTTY_EVENT), or the user. */
  pets: PetRef[];
  /** The user said which pet it was (or none). */
  assigned?: boolean;
  /** Pets only the camera matched. */
  camera_pets?: PetRef[];
  /** Grams. */
  weight?: number | null;
  /** Grams left in the drum. */
  waste?: number | null;
  size?: number;
  video: string;
  thumbnail: string | null;
  before: string | null;
  after: string | null;
  portrait: string | null;
}

export interface RecordingDevice {
  device_id: string;
  device: string;
  enabled: boolean;
  recording: boolean;
  keep_days: number;
  usage: number;
  /** The pets the device knows. */
  pets?: PetRef[];
  count: number;
}

export interface DayCount {
  day: string;
  count: number;
}

export interface RecordingsResult {
  recordings: Recording[];
  devices: RecordingDevice[];
  /** The day shown ("latest" resolved), null without recordings. */
  day: string | null;
  /** Days with recordings, newest first. */
  days: DayCount[];
}

/** Answer of `petlibro_mqtt/recordings/without_visit`. */
export interface WithoutVisitResult {
  recordings: Recording[];
  /** Bytes of all their files. */
  size: number;
}

export interface RecordingsRequest {
  device_id?: string;
  day?: string;
  pet_id?: number;
  limit?: number;
}
