import type { JsonSchema } from "./types";

export type JsonObject = Record<string, unknown>;

export function asSchemaObject(value: unknown): JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? value as JsonObject
    : {};
}

export function asSchemaArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

export function initialSchemaValue(schema: JsonSchema, required = true): unknown {
  if (schema.default !== undefined) {
    return JSON.parse(JSON.stringify(schema.default)) as unknown;
  }
  if (!required) return undefined;
  if (schema.type === "object" || schema.properties) {
    const requiredFields = new Set(schema.required ?? []);
    return Object.fromEntries(
      Object.entries(schema.properties ?? {}).map(([key, child]) => [
        key,
        initialSchemaValue(child, requiredFields.has(key)),
      ]),
    );
  }
  if (schema.type === "array") return [];
  if (schema.type === "boolean") return false;
  return "";
}

function buildValue(schema: JsonSchema, value: unknown, required: boolean): unknown {
  if (schema.type === "object" || schema.properties) {
    const current = asSchemaObject(value);
    const requiredFields = new Set(schema.required ?? []);
    const entries = Object.entries(schema.properties ?? {}).flatMap(([key, child]) => {
      const built = buildValue(child, current[key], requiredFields.has(key));
      return built === undefined ? [] : [[key, built] as const];
    });
    if (!required && entries.length === 0) return undefined;
    return Object.fromEntries(entries);
  }
  if (schema.type === "array") {
    const values = asSchemaArray(value);
    if (!required && values.length === 0) return undefined;
    return values.map((item) => buildValue(schema.items ?? {}, item, true));
  }
  if (schema.type === "boolean") {
    return value === undefined && !required ? undefined : Boolean(value);
  }
  if (value === "" || value === undefined || value === null) {
    return required ? value ?? "" : undefined;
  }
  if (schema.type === "number" || schema.type === "integer") return Number(value);
  return value;
}

export function buildSchemaArguments(
  schema: JsonSchema,
  value: unknown,
): Record<string, unknown> {
  const built = buildValue(schema, value, true);
  return asSchemaObject(built);
}
