import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import ConfirmDialog from "../../components/ConfirmDialog.jsx";
import DataTable from "../../components/DataTable.jsx";
import FilterBar from "../../components/FilterBar.jsx";
import FormDrawer from "../../components/FormDrawer.jsx";
import IssuedCredentialDialog from "../../components/IssuedCredentialDialog.jsx";
import { IconPlus } from "../../components/RootAdminIcons.jsx";
import StatusBadge from "../../components/StatusBadge.jsx";
import { useRootAdminResource } from "../../hooks/useRootAdminResource.js";
import { useTableState } from "../../hooks/useTableState.js";
import { useRootAdminToast } from "../../hooks/useToast.js";
import {
  bulkBlockUsers,
  createUser,
  listUsers,
  resetUserPassword,
  toggleUserBlock,
  updateUser,
} from "../../services/rootAdminApi.js";
import {
  INTERFACE_OPTIONS,
  effectiveInterfaces,
  interfaceLabel,
  interfaceTone,
  normalizeInterfaces,
} from "./interfaceAccess.js";

function extractIssuedCredential(res, mode, fallbackUser = null) {
  const user = res?.user || fallbackUser || {};
  const temporary_password = res?.temporary_password;
  if (!temporary_password) {
    throw new Error("Server did not return a temporary password. Retry the action.");
  }
  return {
    username: user.username || fallbackUser?.username || "",
    temporary_password,
    mode,
    is_active: user.is_active ?? fallbackUser?.is_active,
    is_blocked: user.is_blocked ?? fallbackUser?.is_blocked,
  };
}

function formatDate(iso) {
  if (!iso) return "Never";
  try {
    return new Date(iso).toLocaleDateString();
  } catch {
    return iso;
  }
}

export default function UsersPage() {
  const { data, loading, error, reload } = useRootAdminResource(listUsers, "users", {
    subscribeMock: false,
  });
  const { pushToast } = useRootAdminToast();

  const users = data?.users || [];
  const liveMode = true;

  const filterPredicate = useMemo(
    () => (row, filters) => {
      if (filters.status === "ACTIVE" && (!row.is_active || row.is_blocked)) return false;
      if (filters.status === "BLOCKED" && !row.is_blocked) return false;
      if (filters.status === "ROTATE" && !row.must_change_password) return false;
      if (filters.interface && filters.interface !== "ALL") {
        const ifaces = effectiveInterfaces(row);
        if (!ifaces.includes(filters.interface)) return false;
      }
      return true;
    },
    []
  );

  const table = useTableState(users, {
    initialSortKey: "pid",
    initialSortDir: "desc",
    searchFields: [
      "username",
      "role",
      (r) => effectiveInterfaces(r).map(interfaceLabel).join(" "),
      "pid",
    ],
    getRowId: (r) => r.pid,
    filterPredicate,
  });

  // Drawer state
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingUser, setEditingUser] = useState(null);
  const [formState, setFormState] = useState({
    username: "",
    interfaces: ["caller"],
    is_active: true,
  });
  const [formError, setFormError] = useState("");
  const [saving, setSaving] = useState(false);

  // Issued temp credential modal
  const [issuedCredential, setIssuedCredential] = useState(null);

  // Block / Unblock / Password reset confirmation
  const [blockTarget, setBlockTarget] = useState(null);
  const [blockReason, setBlockReason] = useState("");
  const [resetTarget, setResetTarget] = useState(null);
  const [actionBusy, setActionBusy] = useState(false);

  const openCreate = () => {
    setEditingUser(null);
    setFormState({ username: "", interfaces: ["caller"], is_active: true });
    setFormError("");
    setDrawerOpen(true);
  };

  const openEdit = (user) => {
    setEditingUser(user);
    setFormState({
      username: user.username,
      interfaces: effectiveInterfaces(user),
      is_active: Boolean(user.is_active),
    });
    setFormError("");
    setDrawerOpen(true);
  };

  const toggleInterface = (key) => {
    setFormState((prev) => {
      const exists = prev.interfaces.includes(key);
      return {
        ...prev,
        interfaces: exists
          ? prev.interfaces.filter((k) => k !== key)
          : normalizeInterfaces([...prev.interfaces, key]),
      };
    });
  };

  const handleSubmitForm = async () => {
    setFormError("");
    if (!formState.username.trim()) {
      setFormError("Username is required.");
      return;
    }
    const interfaces = normalizeInterfaces(formState.interfaces);
    if (!interfaces.length) {
      setFormError("Select at least one interface: Analytics, Caller Admin, or Caller.");
      return;
    }
    const payload = {
      username: formState.username,
      interfaces,
      is_active: formState.is_active,
    };
    setSaving(true);
    try {
      if (editingUser) {
        await updateUser(editingUser.pid, payload);
        pushToast(`Updated user "${formState.username}" and interface access.`);
        setDrawerOpen(false);
        reload();
      } else {
        const res = await createUser(payload);
        const issued = extractIssuedCredential(res, "created");
        setDrawerOpen(false);
        setIssuedCredential(issued);
        pushToast(`Created user "${issued.username}". Copy the temporary password now.`);
        reload();
      }
    } catch (err) {
      setFormError(err?.message || "Failed to save user.");
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmBlock = async () => {
    if (!blockTarget) return;
    setActionBusy(true);
    try {
      const nextBlock = !blockTarget.is_blocked;
      await toggleUserBlock(blockTarget.pid, {
        block: nextBlock,
        reason: blockReason.trim(),
      });
      pushToast(
        nextBlock
          ? `Blocked account "${blockTarget.username}" and revoked active sessions.`
          : `Unblocked account "${blockTarget.username}".`
      );
      setBlockTarget(null);
      setBlockReason("");
      reload();
    } catch (err) {
      pushToast(err?.message || "Action failed.", { type: "error" });
    } finally {
      setActionBusy(false);
    }
  };

  const handleConfirmResetPassword = async () => {
    if (!resetTarget) return;
    setActionBusy(true);
    try {
      const res = await resetUserPassword(resetTarget.pid);
      const issued = extractIssuedCredential(res, "reset", resetTarget);
      setResetTarget(null);
      setIssuedCredential(issued);
      pushToast(`Issued temporary password for "${issued.username}". Copy it now.`);
      reload();
    } catch (err) {
      pushToast(err?.message || "Password reset failed.", { type: "error" });
    } finally {
      setActionBusy(false);
    }
  };

  const handleBulkBlock = async (block) => {
    const ids = Array.from(table.selectedIds);
    if (!ids.length) return;
    try {
      await bulkBlockUsers(ids, block);
      table.clearSelection();
      pushToast(`${block ? "Blocked" : "Unblocked"} ${ids.length} selected account(s).`);
      reload();
    } catch (err) {
      pushToast(err?.message || "Bulk operation failed.", { type: "error" });
    }
  };

  const columns = [
    {
      key: "pid",
      label: "PID",
      sortable: true,
      width: "80px",
      render: (r) => <span className="ra-code">#{r.pid}</span>,
    },
    {
      key: "username",
      label: "Username",
      sortable: true,
      render: (r) => (
        <div>
          <Link
            to={`/root-admin/users/${r.pid}`}
            style={{ fontWeight: 600, color: "var(--ra-primary)", textDecoration: "none" }}
          >
            {r.username}
          </Link>
          <div style={{ fontSize: "11px", color: "var(--ra-text-muted)" }}>
            token_v{r.token_version} · Last login: {formatDate(r.last_login_at)}
          </div>
        </div>
      ),
    },
    {
      key: "interfaces",
      label: "Interface Access",
      render: (r) => {
        const ifaces = effectiveInterfaces(r);
        return ifaces.length > 0 ? (
          <div style={{ display: "flex", gap: "4px", flexWrap: "wrap" }}>
            {ifaces.map((key) => (
              <StatusBadge key={key} tone={interfaceTone(key)}>
                {interfaceLabel(key)}
              </StatusBadge>
            ))}
          </div>
        ) : (
          <StatusBadge tone="warning">No Access</StatusBadge>
        );
      },
    },
    {
      key: "status",
      label: "Account State",
      render: (r) => (
        <div style={{ display: "flex", gap: "4px", flexWrap: "wrap" }}>
          {r.is_blocked || r.account_status === "blocked" ? (
            <StatusBadge tone="danger">Blocked</StatusBadge>
          ) : r.is_active === false || r.account_status === "inactive" ? (
            <StatusBadge tone="neutral">Inactive</StatusBadge>
          ) : (
            <StatusBadge tone="success">Active</StatusBadge>
          )}
          {r.credential_status === "reset_required" ? (
            <StatusBadge tone="danger">Reset Required</StatusBadge>
          ) : r.credential_status === "temporary_password_issued" || r.must_change_password ? (
            <StatusBadge tone="warning">Temp Password</StatusBadge>
          ) : (
            <StatusBadge tone="neutral">Configured</StatusBadge>
          )}
        </div>
      ),
    },
    {
      key: "actions",
      label: "Actions",
      render: (r) => (
        <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
          <Link to={`/root-admin/users/${r.pid}`} className="ra-btn ra-btn-sm">
            Details
          </Link>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => openEdit(r)}>
            Edit
          </button>
          <button type="button" className="ra-btn ra-btn-sm" onClick={() => setResetTarget(r)}>
            Reset PW
          </button>
          <button
            type="button"
            className={`ra-btn ra-btn-sm ${r.is_blocked ? "" : "ra-btn-danger"}`}
            onClick={() => {
              setBlockReason(r.blocked_reason || "");
              setBlockTarget(r);
            }}
          >
            {r.is_blocked ? "Unblock" : "Block"}
          </button>
        </div>
      ),
    },
  ];

  return (
    <div style={{ display: "grid", gap: "16px" }}>
      <div className="ra-page-header">
        <div>
          <h1>Users & Access Management</h1>
          <p>
            Live module connected to Neon via Analytics Backend{" "}
            <span className="ra-code">/api/root-admin/users</span>. Independently assignable interfaces:
            Analytics, Caller Admin, Caller — no inheritance, no AC-level scoping, no Root Admin elevation.
            {liveMode ? " Other Root Admin modules remain in demonstration mode." : null}
          </p>
        </div>
        <div className="ra-page-actions">
          <button type="button" className="ra-btn ra-btn-primary" onClick={openCreate}>
            <IconPlus size={15} />
            Create User
          </button>
        </div>
      </div>

      <FilterBar
        search={table.search}
        onSearchChange={table.setSearch}
        searchPlaceholder="Search by username, PID, or interface..."
        onReset={table.resetFilters}
        filters={[
          {
            key: "status",
            label: "Filter by account state",
            value: table.filters.status || "ALL",
            onChange: (v) => table.setFilter("status", v),
            options: [
              { value: "ALL", label: "All States" },
              { value: "ACTIVE", label: "Active Only" },
              { value: "BLOCKED", label: "Blocked Only" },
              { value: "ROTATE", label: "Must Change Password" },
            ],
          },
          {
            key: "interface",
            label: "Filter by interface",
            value: table.filters.interface || "ALL",
            onChange: (v) => table.setFilter("interface", v),
            options: [
              { value: "ALL", label: "All Interfaces" },
              { value: "analytics", label: "Analytics" },
              { value: "caller_admin", label: "Caller Admin" },
              { value: "caller", label: "Caller" },
            ],
          },
        ]}
      />

      <DataTable
        columns={columns}
        rows={table.pagedRows}
        getRowId={(r) => r.pid}
        loading={loading && !data}
        error={error}
        onRetry={reload}
        sortKey={table.sortKey}
        sortDir={table.sortDir}
        onSort={table.toggleSort}
        selectable
        selectedIds={table.selectedIds}
        onToggleRow={table.toggleRow}
        onToggleAll={table.toggleAllVisible}
        onClearSelection={table.clearSelection}
        bulkActions={
          <>
            <button type="button" className="ra-btn ra-btn-sm ra-btn-danger" onClick={() => handleBulkBlock(true)}>
              Block Selected
            </button>
            <button type="button" className="ra-btn ra-btn-sm" onClick={() => handleBulkBlock(false)}>
              Unblock Selected
            </button>
          </>
        }
        page={table.page}
        totalPages={table.totalPages}
        pageSize={table.pageSize}
        totalItems={table.sortedRows.length}
        onPageChange={table.setPage}
        onPageSizeChange={table.setPageSize}
      />

      <FormDrawer
        open={drawerOpen}
        title={editingUser ? `Edit User · ${editingUser.username}` : "Create User"}
        subtitle="Three independent interfaces. Any nonempty combination is valid. Root Admin cannot be granted here."
        onClose={() => setDrawerOpen(false)}
        onSubmit={handleSubmitForm}
        submitLabel={editingUser ? "Save Changes" : "Create & Issue Temp Credential"}
        submitting={saving}
        error={formError}
      >
        <div className="ra-form-field">
          <label className="ra-form-label" htmlFor="ra-user-username">
            Username
          </label>
          <input
            id="ra-user-username"
            className="ra-input"
            value={formState.username}
            onChange={(e) => setFormState((p) => ({ ...p, username: e.target.value }))}
            placeholder="e.g. demo.analyst.01"
            required
          />
          <span className="ra-form-hint">Must be unique across call_centre_user. Root usernames are disallowed.</span>
        </div>

        <div className="ra-form-field">
          <span className="ra-form-label">
            Interface Access (<span className="ra-code">user_role_assignments</span>)
          </span>
          <span className="ra-form-hint" style={{ display: "block", marginBottom: "8px" }}>
            Select any combination. Caller Admin does not include Caller workspace. Analytics does not include Caller Admin.
          </span>
          {INTERFACE_OPTIONS.map((opt) => (
            <label key={opt.key} className="ra-checkbox-card">
              <input
                type="checkbox"
                checked={formState.interfaces.includes(opt.key)}
                onChange={() => toggleInterface(opt.key)}
              />
              <div>
                <strong>
                  {opt.label} ({opt.path})
                </strong>
                <div className="ra-form-hint">{opt.hint}</div>
              </div>
            </label>
          ))}
        </div>

        <label className="ra-checkbox-card">
          <input
            type="checkbox"
            checked={formState.is_active}
            onChange={(e) => setFormState((p) => ({ ...p, is_active: e.target.checked }))}
          />
          <div>
            <strong>Account Active</strong>
            <div className="ra-form-hint">Uncheck to mark account inactive without deleting audit history.</div>
          </div>
        </label>
      </FormDrawer>

      <ConfirmDialog
        open={Boolean(blockTarget)}
        title={blockTarget?.is_blocked ? `Unblock "${blockTarget?.username}"?` : `Block "${blockTarget?.username}"?`}
        message={
          blockTarget?.is_blocked
            ? "Restores login eligibility and reactivates the account."
            : "Immediately blocks authentication and increments token_version to revoke active sessions."
        }
        confirmLabel={blockTarget?.is_blocked ? "Unblock Account" : "Block Account"}
        tone={blockTarget?.is_blocked ? "primary" : "danger"}
        busy={actionBusy}
        onCancel={() => setBlockTarget(null)}
        onConfirm={handleConfirmBlock}
      >
        {!blockTarget?.is_blocked && (
          <div className="ra-form-field">
            <label className="ra-form-label" htmlFor="ra-block-reason">
              Block Reason (recorded in audit log)
            </label>
            <input
              id="ra-block-reason"
              className="ra-input"
              value={blockReason}
              onChange={(e) => setBlockReason(e.target.value)}
              placeholder="e.g. Shift rotation audit or security policy violation"
            />
          </div>
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={Boolean(resetTarget)}
        title={`Reset password for "${resetTarget?.username}"?`}
        message={
          resetTarget?.is_blocked
            ? "Generates a one-time temporary password and invalidates existing sessions. This account is blocked — unblock it before the user can sign in."
            : resetTarget && resetTarget.is_active === false
              ? "Generates a one-time temporary password and invalidates existing sessions. This account is inactive — activate it before the user can sign in."
              : "Generates a one-time temporary password, sets must_change_password = true, invalidates existing sessions, and preserves the user identity. The user must change this password on next login."
        }
        confirmLabel="Issue Temporary Password"
        busy={actionBusy}
        onCancel={() => setResetTarget(null)}
        onConfirm={handleConfirmResetPassword}
      />

      <IssuedCredentialDialog
        credential={issuedCredential}
        onClose={() => setIssuedCredential(null)}
      />
    </div>
  );
}
