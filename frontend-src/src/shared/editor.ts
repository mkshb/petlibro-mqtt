// The cards' editors: one `ha-form`, labels in the user's language, empty
// fields left out of the card's configuration.
import type { FormField, HaForm, HomeAssistant, LovelaceCardConfig } from "./ha";
import { fire, language } from "./util";

export abstract class FormEditor extends HTMLElement {
  protected _config?: LovelaceCardConfig;
  protected _hass?: HomeAssistant;
  private _form?: HaForm;

  /** The form's fields. */
  protected abstract schema(hass: HomeAssistant): FormField[];
  /** A field's label in the language. */
  protected abstract label(name: string, lang: string): string | undefined;
  /** Whether a field's value counts as empty (then it is left out). */
  protected isEmpty(_name: string, value: unknown): boolean {
    return !value;
  }

  setConfig(config: LovelaceCardConfig): void {
    this._config = { ...(config || {}) };
    this._render();
  }

  set hass(hass: HomeAssistant) {
    this._hass = hass;
    this._render();
  }

  private _render(): void {
    if (!this._hass || !this._config) return;
    const hass = this._hass;
    const created = !this._form;
    if (!this._form) {
      this._form = document.createElement("ha-form") as HaForm;
      this._form.computeLabel = (field) => this.label(field.name, language(this._hass));
      this._form.addEventListener("value-changed", (ev) => {
        const value = (ev as CustomEvent<{ value: Record<string, unknown> }>).detail.value;
        const config: LovelaceCardConfig = { ...this._config, ...value };
        for (const field of this.schema(hass)) {
          if (this.isEmpty(field.name, config[field.name])) delete config[field.name];
        }
        this._config = config;
        fire(this, "config-changed", { config });
      });
    }
    // hass before the first render: the device selector needs it right away.
    this._form.hass = hass;
    this._form.data = this._config;
    this._form.schema = this.schema(hass);
    if (created) this.appendChild(this._form);
  }
}
