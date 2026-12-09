import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

export type SelectMenuOption = {
  value: string;
  label: string;
  disabled?: boolean;
};

type Props = {
  value: string;
  options: readonly SelectMenuOption[];
  onChange: (value: string) => void;
  ariaLabel: string;
  id?: string;
  disabled?: boolean;
  required?: boolean;
};

export default function SelectMenu({ value, options, onChange, ariaLabel, id, disabled = false, required = false }: Props) {
  const [open, setOpen] = useState(false);
  const generatedId = useId();
  const menuId = `${id ?? generatedId}-options`;
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const optionRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = options.findIndex((option) => option.value === value);
  const focusIndex = selectedIndex >= 0 ? selectedIndex : options.findIndex((option) => !option.disabled);
  const selected = selectedIndex >= 0 ? options[selectedIndex] : undefined;

  useEffect(() => {
    if (!open || disabled) return undefined;
    const handlePointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", handlePointerDown);
    const frame = window.requestAnimationFrame(() => optionRefs.current[Math.max(0, focusIndex)]?.focus());
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      window.cancelAnimationFrame(frame);
    };
  }, [disabled, focusIndex, open]);

  function choose(option: SelectMenuOption) {
    if (option.disabled) return;
    onChange(option.value);
    setOpen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus());
  }

  function moveFocus(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === "Escape") {
      event.preventDefault();
      setOpen(false);
      triggerRef.current?.focus();
      return;
    }
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const enabledIndexes = options.flatMap((option, optionIndex) => option.disabled ? [] : [optionIndex]);
    const currentPosition = enabledIndexes.indexOf(index);
    const nextPosition = event.key === "Home" ? 0
      : event.key === "End" ? enabledIndexes.length - 1
        : event.key === "ArrowDown" ? Math.min(currentPosition + 1, enabledIndexes.length - 1)
          : Math.max(currentPosition - 1, 0);
    optionRefs.current[enabledIndexes[nextPosition]]?.focus();
  }

  return (
    <div className="select-menu" ref={rootRef}>
      <button
        id={id}
        ref={triggerRef}
        type="button"
        className="select-menu-trigger"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={menuId}
        aria-required={required}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setOpen(true);
          }
        }}
      >
        <span>{selected?.label ?? "请选择"}</span>
        <svg className="select-menu-chevron" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><path d="m6 8 4 4 4-4" /></svg>
      </button>
      <div id={menuId} className={`select-menu-options${open ? " open" : ""}`} role="listbox" aria-label={ariaLabel} aria-hidden={!open}>
        {options.map((option, index) => (
          <button
            key={`${option.value}-${index}`}
            ref={(node) => { optionRefs.current[index] = node; }}
            type="button"
            role="option"
            aria-selected={option.value === value}
            disabled={option.disabled}
            tabIndex={open ? 0 : -1}
            className={option.value === value ? "selected" : ""}
            onClick={() => choose(option)}
            onKeyDown={(event) => moveFocus(event, index)}
          >
            <span>{option.label}</span><span className="select-menu-check" aria-hidden="true">✓</span>
          </button>
        ))}
      </div>
    </div>
  );
}
