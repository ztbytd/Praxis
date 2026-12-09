import type { JsonSchema } from "./types";
import { asSchemaArray, asSchemaObject, initialSchemaValue } from "./schemaValues";
import SelectMenu from "./components/SelectMenu";

type SchemaFieldProps = {
  schema: JsonSchema;
  value: unknown;
  onChange: (value: unknown) => void;
  label: string;
  required?: boolean;
};
export function SchemaField({
  schema,
  value,
  onChange,
  label,
  required = false,
}: SchemaFieldProps) {
  if (schema.type === "object" || schema.properties) {
    if (!required && value === undefined) {
      return (
        <fieldset className="schema-group">
          <legend>{schema.title ?? label}（可选）</legend>
          {schema.description && <small>{schema.description}</small>}
          <button
            type="button"
            onClick={() => onChange(initialSchemaValue(schema, true))}
          >
            设置此对象
          </button>
        </fieldset>
      );
    }
    const current = asSchemaObject(value);
    const requiredFields = new Set(schema.required ?? []);
    return (
      <fieldset className="schema-group">
        <legend>{schema.title ?? label}</legend>
        {schema.description && <small>{schema.description}</small>}
        {Object.entries(schema.properties ?? {}).map(([key, child]) => (
          <SchemaField
            key={key}
            schema={child}
            value={current[key]}
            label={child.title ?? key}
            required={requiredFields.has(key)}
            onChange={(next) => onChange({ ...current, [key]: next })}
          />
        ))}
        {!required && <button type="button" onClick={() => onChange(undefined)}>清除此对象</button>}
      </fieldset>
    );
  }

  if (schema.type === "array") {
    const current = asSchemaArray(value);
    const itemSchema = schema.items ?? {};
    return (
      <fieldset className="schema-group">
        <legend>{schema.title ?? label}{required ? " *" : ""}</legend>
        {schema.description && <small>{schema.description}</small>}
        {current.map((item, index) => (
          <div className="schema-array-item" key={index}>
            <SchemaField
              schema={itemSchema}
              value={item}
              label={`${itemSchema.title ?? label} ${index + 1}`}
              required
              onChange={(next) => {
                const updated = [...current];
                updated[index] = next;
                onChange(updated);
              }}
            />
            <button
              type="button"
              onClick={() => onChange(current.filter((_, itemIndex) => itemIndex !== index))}
            >
              删除此项
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() => onChange([...current, initialSchemaValue(itemSchema)])}
        >
          添加一项
        </button>
      </fieldset>
    );
  }

  if (schema.enum?.length) {
    return (
      <div className="field">
        <span>{schema.title ?? label}{required ? " *" : ""}</span>
        <SelectMenu
          ariaLabel={label}
          required={required}
          value={value === undefined ? "" : String(value)}
          onChange={(nextValue) => {
            const selected = schema.enum?.find(
              (candidate) => String(candidate) === nextValue,
            );
            onChange(selected);
          }}
          options={[{ value: "", label: required ? "请选择" : "未设置", disabled: required }, ...schema.enum.map((option) => ({ value: String(option), label: String(option) }))]}
        />
        {schema.description && <small>{schema.description}</small>}
      </div>
    );
  }

  if (schema.type === "boolean") {
    return (
      <div className="field">
        <span>{schema.title ?? label}{required ? " *" : ""}</span>
        <SelectMenu
          ariaLabel={label}
          required={required}
          value={value === undefined ? "" : String(Boolean(value))}
          onChange={(nextValue) => onChange(nextValue === "" ? undefined : nextValue === "true")}
          options={[...(!required ? [{ value: "", label: "未设置" }] : []), { value: "false", label: "false" }, { value: "true", label: "true" }]}
        />
        {schema.description && <small>{schema.description}</small>}
      </div>
    );
  }

  const numeric = schema.type === "number" || schema.type === "integer";
  return (
    <label className="field">
      {schema.title ?? label}{required ? " *" : ""}
      <input
        aria-label={label}
        type={numeric ? "number" : "text"}
        step={schema.type === "integer" ? "1" : numeric ? "any" : undefined}
        required={required}
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(event) => onChange(event.target.value)}
      />
      {schema.description && <small>{schema.description}</small>}
    </label>
  );
}
