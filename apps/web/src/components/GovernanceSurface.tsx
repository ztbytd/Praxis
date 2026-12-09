import type { ReactNode } from "react";

type SectionHeaderProps = {
  title: string;
  titleId?: string;
  description: string;
  actions?: ReactNode;
};

type EmptyStateProps = {
  title: string;
  description: string;
};

type FieldProps = {
  id: string;
  label: string;
  help: string;
  hint?: string;
  className?: string;
  children: ReactNode;
};

export function GovernanceSectionHeader({ title, titleId, description, actions }: SectionHeaderProps) {
  return (
    <div className="governance-section-heading">
      <div>
        <h2 id={titleId}>{title}</h2>
        <p>{description}</p>
      </div>
      {actions && <div className="governance-section-actions">{actions}</div>}
    </div>
  );
}

export function GovernanceEmptyState({ title, description }: EmptyStateProps) {
  return (
    <div className="governance-empty-state">
      <span className="governance-empty-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
          <path d="M5 7.5h14M7.5 4.5h9M7 11.5h10v8H7z" />
          <path d="M10 15.5h4" />
        </svg>
      </span>
      <strong>{title}</strong>
      <p>{description}</p>
    </div>
  );
}

export function GovernanceField({ id, label, help, hint, className = "", children }: FieldProps) {
  const helpId = `${id}-help`;
  return (
    <div className={`field governance-field ${className}`.trim()}>
      <div className="field-label-row">
        <label htmlFor={id}>{label}</label>
        <span className="field-help">
          <button type="button" className="field-help-trigger" aria-label={`${label}填写说明`} aria-describedby={helpId}>?</button>
          <span className="field-help-content" id={helpId} role="tooltip">{help}</span>
        </span>
      </div>
      {children}
      {hint && <small>{hint}</small>}
    </div>
  );
}
