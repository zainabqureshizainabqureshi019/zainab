# Database migrations

Apply migrations manually in order using the Neon SQL Editor.

For each migration:

1. Back up the database.
2. Review the SQL.
3. Apply the forward migration once.
4. Verify the constraint and representative records.
5. Do not rerun destructive operations or reset data.

## 001 - Role compatibility

Forward migration: `001_role_compatibility.sql`

This migration:

- preserves every user record;
- preserves every password hash;
- stops without changing accounts if `staff` or any unexpected role exists;
- sets the approved default role to `cashier`;
- replaces the role constraint with `admin`, `manager`, and `cashier`.

The `staff` mapping must be reviewed manually. The migration reports the
number of legacy accounts and does not infer whether they should become
`cashier` or `manager`.

Rollback, if needed and explicitly approved:

```sql
ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE users
  ADD CONSTRAINT users_role_check
  CHECK (role IN ('admin', 'staff'));
```

This rollback is not a role remapping operation. It only restores the old
constraint; manual role review is still required for any account that is not
`admin` or `staff`.
