import type { Account } from "../types";

type Props = {
  id: string;
  ariaLabel: string;
  accounts: Account[];
  selectedIds: string[];
  onChange: (selectedIds: string[]) => void;
  required?: boolean;
};

export default function AccountMultiSelect({ id, ariaLabel, accounts, selectedIds, onChange, required = false }: Props) {
  function toggle(accountId: string, checked: boolean) {
    onChange(checked
      ? [...new Set([...selectedIds, accountId])]
      : selectedIds.filter((item) => item !== accountId));
  }

  return (
    <div
      id={id}
      className="account-multi-select"
      role="group"
      aria-label={ariaLabel}
      aria-required={required}
    >
      {accounts.length ? accounts.map((account) => {
        const selected = selectedIds.includes(account.id);
        return (
          <label key={account.id} className={`account-choice${selected ? " selected" : ""}`}>
            <input
              type="checkbox"
              aria-label={`${account.display_name} · ${account.username}`}
              checked={selected}
              onChange={(event) => toggle(account.id, event.currentTarget.checked)}
            />
            <span className="account-choice-avatar" aria-hidden="true">{account.display_name.trim().slice(0, 1).toUpperCase()}</span>
            <span className="account-choice-copy"><strong>{account.display_name}</strong><small>@{account.username}</small></span>
            <span className="account-choice-state" aria-hidden="true">{selected ? "已选择" : "选择"}</span>
          </label>
        );
      }) : <p className="account-choice-empty">暂无可用账号</p>}
      {required && !selectedIds.length && <p className="account-choice-required">请至少选择一名审批人</p>}
    </div>
  );
}
