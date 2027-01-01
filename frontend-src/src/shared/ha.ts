// The parts of Home Assistant's frontend objects the cards use. Home
// Assistant does not publish these types; they follow its frontend source.

export interface EntityAttributes {
  friendly_name?: string;
  entity_picture?: string;
  options?: string[];
  min?: number;
  max?: number;
  step?: number;
  [key: string]: unknown;
}

export interface HassEntity {
  entity_id: string;
  state: string;
  attributes: EntityAttributes;
}

/** An entry of the entity registry as the frontend gets it (`hass.entities`). */
export interface EntityRegistryEntry {
  entity_id: string;
  platform: string;
  device_id?: string | null;
  translation_key?: string | null;
}

/** An entry of the device registry (`hass.devices`). */
export interface DeviceRegistryEntry {
  id: string;
  name?: string | null;
  name_by_user?: string | null;
  identifiers?: [string, string][];
}

export interface HomeAssistant {
  states: Record<string, HassEntity>;
  entities: Record<string, EntityRegistryEntry>;
  devices: Record<string, DeviceRegistryEntry>;
  language?: string;
  locale?: { language?: string; time_zone?: string };
  config?: { time_zone?: string };
  themes?: { darkMode?: boolean };
  user?: { is_admin?: boolean };
  formatEntityState?(stateObj: HassEntity, state?: string): string;
  localize?(key: string, ...args: unknown[]): string;
  callService(domain: string, service: string, data?: Record<string, unknown>): Promise<unknown>;
  callWS<T>(message: Record<string, unknown>): Promise<T>;
}

/** What every card gets from a dashboard. */
export interface LovelaceCardConfig {
  type?: string;
  [key: string]: unknown;
}

/** `ha-form`, the form element of Home Assistant's frontend. */
export interface HaForm extends HTMLElement {
  hass?: HomeAssistant;
  data?: Record<string, unknown>;
  schema?: FormField[];
  computeLabel?: (field: FormField) => string | undefined;
}

export interface FormField {
  name: string;
  selector: Record<string, unknown>;
}

/** `ha-camera-stream`, Home Assistant's camera player. */
export interface HaCameraStream extends HTMLElement {
  hass?: HomeAssistant;
  stateObj?: HassEntity;
  muted?: boolean;
  controls?: boolean;
}

declare global {
  interface Window {
    customCards?: { type: string; name: string; description: string; preview?: boolean }[];
    loadCardHelpers?: () => Promise<{ createCardElement(config: Record<string, unknown>): HTMLElement }>;
  }
}
