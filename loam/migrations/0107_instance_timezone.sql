-- loam's timezone as Settings → Timezone stores it (ADR 0059): an IANA name, or NULL while none is
-- stored, when the clock is UTC. LOAM_TIMEZONE, when the environment sets one, is the clock instead, and Settings
-- can't change it. Checked against zoneinfo where it's written (loam.instance.put_timezone, with loam.config.zone)
-- and read (loam.instance.load_timezone). An existing instance stores none: it runs on its LOAM_TIMEZONE, which
-- compose.yml always gave it (UTC where nothing set one), as before.
ALTER TABLE instance ADD COLUMN timezone TEXT CHECK (timezone <> '');
