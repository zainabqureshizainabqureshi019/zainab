-- PostgreSQL and Neon-compatible forward migration.
-- This migration intentionally performs no automatic role remapping.

DO $$
DECLARE
  staff_count INTEGER;
  unexpected_roles TEXT;
  null_role_count INTEGER;
BEGIN
  LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE;

  SELECT COUNT(*) INTO staff_count
  FROM users
  WHERE role = 'staff';

  IF staff_count > 0 THEN
    RAISE EXCEPTION
      'Manual role review required: % account(s) use the legacy staff role.',
      staff_count;
  END IF;

  SELECT COUNT(*) INTO null_role_count
  FROM users
  WHERE role IS NULL;

  IF null_role_count > 0 THEN
    RAISE EXCEPTION
      'Manual role review required: % account(s) have a NULL role.',
      null_role_count;
  END IF;

  SELECT string_agg(DISTINCT role, ', ' ORDER BY role)
  INTO unexpected_roles
  FROM users
  WHERE role NOT IN ('admin', 'manager', 'cashier');

  IF unexpected_roles IS NOT NULL THEN
    RAISE EXCEPTION
      'Manual role review required: unexpected role values found: %.',
      unexpected_roles;
  END IF;
END $$;

ALTER TABLE users ALTER COLUMN role SET DEFAULT 'cashier';

ALTER TABLE users DROP CONSTRAINT IF EXISTS users_role_check;

ALTER TABLE users
  ADD CONSTRAINT users_role_check
  CHECK (role IN ('admin', 'manager', 'cashier'));
