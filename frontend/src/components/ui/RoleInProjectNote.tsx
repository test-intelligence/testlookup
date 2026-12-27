/** In place of what a project keeps for its QA leads, for a reader whose role in it is lower (`useRoleInProject`). */
export default function RoleInProjectNote({ what }: { what: string }) {
  return (
    <p data-role-in-project-note="" className="py-8 text-center text-sm text-[var(--color-text-muted)]">
      {what} for QA leads of this project. Your role in this project is lower; ask one of them or an administrator to
      raise it.
    </p>
  )
}
