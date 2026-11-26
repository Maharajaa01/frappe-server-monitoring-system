// Storage categories keep one colour each everywhere they appear.
export const CATS = [
	{ key: "database_size", label: "Database", color: "var(--s1)" },
	{ key: "private_files_size", label: "Private files", color: "var(--s2)" },
	{ key: "public_files_size", label: "Public files", color: "var(--s3)" },
	{ key: "backup_size", label: "Backups", color: "var(--s4)" },
	{ key: "logs_size", label: "Logs", color: "var(--s5)" },
	{ key: "other_files_size", label: "Other site files", color: "var(--s6)" },
];
export const siteParts = (site) => CATS.map((c) => ({ label: c.label, color: c.color, value: site[c.key] || 0, known: site[c.key] != null }));
