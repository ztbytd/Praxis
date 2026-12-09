import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { SchemaField } from "./schemaForm";
import { buildSchemaArguments, initialSchemaValue } from "./schemaValues";
import type { JsonSchema } from "./types";

const schema: JsonSchema = {
  type: "object",
  properties: {
    profile: {
      type: "object",
      title: "资料",
      properties: {
        name: { type: "string", title: "姓名" },
        age: { type: "integer", title: "年龄" },
        active: { type: "boolean", title: "启用" },
      },
      required: ["name", "age"],
    },
    tags: {
      type: "array",
      title: "标签",
      items: { type: "string", title: "标签值" },
    },
    note: { type: "string", title: "备注" },
  },
  required: ["profile"],
};

function Harness() {
  const [value, setValue] = useState(initialSchemaValue(schema));
  return (
    <>
      <SchemaField
        schema={schema}
        value={value}
        label="调用参数"
        required
        onChange={setValue}
      />
      <output data-testid="value">{JSON.stringify(value)}</output>
    </>
  );
}

describe("SchemaField", () => {
  it("renders nested objects and supports array item editing", () => {
    render(<Harness />);

    fireEvent.change(screen.getByLabelText("姓名"), { target: { value: "示例用户" } });
    fireEvent.change(screen.getByLabelText("年龄"), { target: { value: "23" } });
    fireEvent.click(screen.getByRole("button", { name: "启用" }));
    fireEvent.click(screen.getByRole("option", { name: "true" }));
    fireEvent.click(screen.getByRole("button", { name: "添加一项" }));
    fireEvent.change(screen.getByLabelText("标签值 1"), { target: { value: "governance" } });

    expect(screen.getByTestId("value")).toHaveTextContent(
      '{"profile":{"name":"示例用户","age":"23","active":true},"tags":["governance"]}',
    );
  });

  it("builds typed nested arguments and omits empty optional fields", () => {
    expect(
      buildSchemaArguments(schema, {
        profile: { name: "示例用户", age: "23", active: true },
        tags: ["governance", "traceability"],
        note: "",
      }),
    ).toEqual({
      profile: { name: "示例用户", age: 23, active: true },
      tags: ["governance", "traceability"],
    });
  });

  it("creates independent defaults for nested arrays", () => {
    const arraySchema: JsonSchema = {
      type: "array",
      items: {
        type: "object",
        properties: { values: { type: "array", items: { type: "number" } } },
      },
    };

    const first = initialSchemaValue(arraySchema);
    const second = initialSchemaValue(arraySchema);

    expect(first).toEqual([]);
    expect(second).toEqual([]);
    expect(first).not.toBe(second);
  });
});
