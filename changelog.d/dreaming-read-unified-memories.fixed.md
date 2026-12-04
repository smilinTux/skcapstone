Dreaming reads unified SKMemory records again. Since 2026-10-20 the legacy
loader skipped every record with an `id` key, so the dreaming engine gathered
zero memories and skipped every cycle (no dream for 40+ days). It now has its
own reader for both schemas, and "No memories to reflect on" logs at WARNING.
