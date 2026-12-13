-- Generated from app.models.Base.metadata by scripts/generate_schema.py.

-- Schema only: no source database rows or uploaded files are included.

CREATE TABLE admin_users (
	id INTEGER NOT NULL,
	username VARCHAR(80) NOT NULL,
	password_hash VARCHAR(255) NOT NULL,
	role VARCHAR(24) NOT NULL,
	display_name VARCHAR(160) NOT NULL,
	active BOOLEAN NOT NULL,
	session_version INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	last_login_at DATETIME,
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_admin_users_username ON admin_users (username);

CREATE TABLE customers (
	id VARCHAR(36) NOT NULL,
	display_name VARCHAR(200) NOT NULL,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id)
);

CREATE TABLE incoming_updates (
	id INTEGER NOT NULL,
	platform VARCHAR(16) NOT NULL,
	update_id VARCHAR(100) NOT NULL,
	payload JSON NOT NULL,
	status VARCHAR(16) NOT NULL,
	attempts INTEGER NOT NULL,
	last_error VARCHAR(120),
	received_at DATETIME NOT NULL,
	next_attempt_at DATETIME NOT NULL,
	lease_until DATETIME,
	processed_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uq_incoming_platform_update UNIQUE (platform, update_id)
);

CREATE INDEX ix_incoming_ready ON incoming_updates (status, received_at);

CREATE TABLE login_throttles (
	"key" VARCHAR(64) NOT NULL,
	failures INTEGER NOT NULL,
	window_started_at DATETIME NOT NULL,
	locked_until DATETIME,
	PRIMARY KEY ("key")
);

CREATE TABLE owner_activation (
	id INTEGER NOT NULL,
	token_digest VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	used_at DATETIME,
	PRIMARY KEY (id),
	UNIQUE (token_digest)
);

CREATE TABLE poller_leases (
	platform VARCHAR(16) NOT NULL,
	owner VARCHAR(64) NOT NULL,
	expires_at DATETIME NOT NULL,
	PRIMARY KEY (platform)
);

CREATE TABLE admin_invites (
	id VARCHAR(36) NOT NULL,
	token_digest VARCHAR(64) NOT NULL,
	role VARCHAR(24) NOT NULL,
	created_by INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	used_at DATETIME,
	used_by INTEGER,
	PRIMARY KEY (id),
	FOREIGN KEY(created_by) REFERENCES admin_users (id) ON DELETE RESTRICT,
	FOREIGN KEY(used_by) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE UNIQUE INDEX ix_admin_invites_token_digest ON admin_invites (token_digest);

CREATE TABLE admin_sessions (
	token_digest VARCHAR(64) NOT NULL,
	admin_id INTEGER NOT NULL,
	session_version INTEGER NOT NULL,
	csrf_token VARCHAR(64) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	PRIMARY KEY (token_digest),
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE CASCADE
);

CREATE INDEX ix_admin_sessions_admin_id ON admin_sessions (admin_id);

CREATE INDEX ix_admin_sessions_expires_at ON admin_sessions (expires_at);

CREATE TABLE audit_events (
	id INTEGER NOT NULL,
	actor_admin_id INTEGER,
	action VARCHAR(80) NOT NULL,
	object_type VARCHAR(40) NOT NULL,
	object_id VARCHAR(100) NOT NULL,
	detail JSON NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_admin_id) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE INDEX ix_audit_events_action ON audit_events (action);

CREATE INDEX ix_audit_events_actor_admin_id ON audit_events (actor_admin_id);

CREATE TABLE bot_link_challenges (
	id VARCHAR(36) NOT NULL,
	token_digest VARCHAR(64) NOT NULL,
	admin_id INTEGER NOT NULL,
	platform VARCHAR(16) NOT NULL,
	created_at DATETIME NOT NULL,
	expires_at DATETIME NOT NULL,
	used_at DATETIME,
	PRIMARY KEY (id),
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE CASCADE
);

CREATE INDEX ix_bot_link_challenges_admin_id ON bot_link_challenges (admin_id);

CREATE UNIQUE INDEX ix_bot_link_challenges_token_digest ON bot_link_challenges (token_digest);

CREATE TABLE broadcasts (
	id VARCHAR(36) NOT NULL,
	admin_id INTEGER,
	body TEXT NOT NULL,
	audience VARCHAR(16) NOT NULL,
	recipient_count INTEGER NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE TABLE conversations (
	id VARCHAR(36) NOT NULL,
	platform VARCHAR(16) NOT NULL,
	chat_id VARCHAR(100) NOT NULL,
	customer_id VARCHAR(36),
	admin_id INTEGER,
	state VARCHAR(40) NOT NULL,
	draft_data JSON NOT NULL,
	ui_message_id VARCHAR(100),
	panel_hidden_at DATETIME,
	cleared_at DATETIME,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_conversation_platform_chat UNIQUE (platform, chat_id),
	FOREIGN KEY(customer_id) REFERENCES customers (id) ON DELETE SET NULL,
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE INDEX ix_conversations_admin_id ON conversations (admin_id);

CREATE INDEX ix_conversations_customer_id ON conversations (customer_id);

CREATE INDEX ix_conversations_platform ON conversations (platform);

CREATE TABLE platform_identities (
	id INTEGER NOT NULL,
	platform VARCHAR(16) NOT NULL,
	provider_user_id VARCHAR(100) NOT NULL,
	chat_id VARCHAR(100) NOT NULL,
	username VARCHAR(100),
	customer_id VARCHAR(36),
	admin_id INTEGER,
	created_at DATETIME NOT NULL,
	last_seen_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_identity_platform_user UNIQUE (platform, provider_user_id),
	CONSTRAINT uq_identity_platform_admin UNIQUE (platform, admin_id),
	FOREIGN KEY(customer_id) REFERENCES customers (id) ON DELETE SET NULL,
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE INDEX ix_platform_identities_admin_id ON platform_identities (admin_id);

CREATE INDEX ix_platform_identities_customer_id ON platform_identities (customer_id);

CREATE INDEX ix_platform_identities_platform ON platform_identities (platform);

CREATE TABLE conversation_hidden (
	admin_id INTEGER NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	hidden_at DATETIME NOT NULL,
	PRIMARY KEY (admin_id, conversation_id),
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE CASCADE,
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE TABLE conversation_messages (
	id VARCHAR(36) NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	provider_message_id VARCHAR(100),
	revision INTEGER NOT NULL,
	direction VARCHAR(12) NOT NULL,
	actor_label VARCHAR(160) NOT NULL,
	content TEXT NOT NULL,
	message_kind VARCHAR(30) NOT NULL,
	metadata_json JSON NOT NULL,
	deleted_from_chat BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_message_revision UNIQUE (conversation_id, provider_message_id, revision),
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE INDEX ix_conversation_messages_conversation_id ON conversation_messages (conversation_id);

CREATE INDEX ix_message_conversation_created ON conversation_messages (conversation_id, created_at);

CREATE TABLE conversation_read (
	admin_id INTEGER NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	read_at DATETIME NOT NULL,
	PRIMARY KEY (admin_id, conversation_id),
	FOREIGN KEY(admin_id) REFERENCES admin_users (id) ON DELETE CASCADE,
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE
);

CREATE TABLE projects (
	id VARCHAR(36) NOT NULL,
	public_id VARCHAR(24) NOT NULL,
	customer_id VARCHAR(36) NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	title VARCHAR(180) NOT NULL,
	subject_area VARCHAR(40) DEFAULT 'computer' NOT NULL,
	description TEXT NOT NULL,
	deadline_note VARCHAR(120) NOT NULL,
	budget_toman BIGINT,
	staged_payment BOOLEAN DEFAULT 0 NOT NULL,
	requested_extras JSON DEFAULT '[]' NOT NULL,
	status VARCHAR(32) NOT NULL,
	archived_at DATETIME,
	work_due_at DATETIME,
	assigned_admin_id INTEGER,
	created_at DATETIME NOT NULL,
	updated_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(customer_id) REFERENCES customers (id) ON DELETE RESTRICT,
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE RESTRICT,
	FOREIGN KEY(assigned_admin_id) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE INDEX ix_projects_assigned_admin_id ON projects (assigned_admin_id);

CREATE INDEX ix_projects_conversation_id ON projects (conversation_id);

CREATE INDEX ix_projects_customer_id ON projects (customer_id);

CREATE UNIQUE INDEX ix_projects_public_id ON projects (public_id);

CREATE INDEX ix_projects_status ON projects (status);

CREATE INDEX ix_projects_status_updated ON projects (status, updated_at);

CREATE TABLE attachments (
	id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36) NOT NULL,
	stored_key VARCHAR(64) NOT NULL,
	original_name VARCHAR(200) NOT NULL,
	mime_type VARCHAR(120) NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	size_bytes BIGINT NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
	UNIQUE (stored_key)
);

CREATE INDEX ix_attachments_project_id ON attachments (project_id);

CREATE INDEX ix_attachments_sha256 ON attachments (sha256);

CREATE TABLE conversation_files (
	id VARCHAR(36) NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	message_id VARCHAR(36) NOT NULL,
	stored_key VARCHAR(64) NOT NULL,
	original_name VARCHAR(200) NOT NULL,
	mime_type VARCHAR(120) NOT NULL,
	sha256 VARCHAR(64) NOT NULL,
	size_bytes BIGINT NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE,
	FOREIGN KEY(message_id) REFERENCES conversation_messages (id) ON DELETE CASCADE,
	UNIQUE (stored_key)
);

CREATE INDEX ix_conversation_files_conversation_id ON conversation_files (conversation_id);

CREATE INDEX ix_conversation_files_message_id ON conversation_files (message_id);

CREATE INDEX ix_conversation_files_sha256 ON conversation_files (sha256);

CREATE TABLE outbox_messages (
	id INTEGER NOT NULL,
	dedupe_key VARCHAR(160) NOT NULL,
	platform VARCHAR(16) NOT NULL,
	chat_id VARCHAR(100) NOT NULL,
	conversation_id VARCHAR(36) NOT NULL,
	transcript_message_id VARCHAR(36),
	operation VARCHAR(12) NOT NULL,
	provider_message_id VARCHAR(100),
	use_as_ui BOOLEAN NOT NULL,
	force_send BOOLEAN NOT NULL,
	body TEXT NOT NULL,
	keyboard JSON,
	status VARCHAR(16) NOT NULL,
	attempts INTEGER NOT NULL,
	last_error VARCHAR(120),
	created_at DATETIME NOT NULL,
	next_attempt_at DATETIME NOT NULL,
	lease_until DATETIME,
	sent_at DATETIME,
	PRIMARY KEY (id),
	UNIQUE (dedupe_key),
	FOREIGN KEY(conversation_id) REFERENCES conversations (id) ON DELETE CASCADE,
	FOREIGN KEY(transcript_message_id) REFERENCES conversation_messages (id) ON DELETE SET NULL
);

CREATE INDEX ix_outbox_messages_conversation_id ON outbox_messages (conversation_id);

CREATE INDEX ix_outbox_ready ON outbox_messages (status, next_attempt_at);

CREATE TABLE project_deliveries (
	id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36) NOT NULL,
	submitted_by INTEGER,
	status VARCHAR(16) NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
	FOREIGN KEY(submitted_by) REFERENCES admin_users (id) ON DELETE SET NULL
);

CREATE INDEX ix_project_deliveries_project_id ON project_deliveries (project_id);

CREATE TABLE project_events (
	id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36) NOT NULL,
	actor_type VARCHAR(16) NOT NULL,
	actor_id VARCHAR(80) NOT NULL,
	event_type VARCHAR(40) NOT NULL,
	note TEXT NOT NULL,
	private BOOLEAN NOT NULL,
	created_at DATETIME NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_project_events_project_id ON project_events (project_id);

CREATE TABLE payment_stages (
	id VARCHAR(36) NOT NULL,
	project_id VARCHAR(36) NOT NULL,
	delivery_id VARCHAR(36) NOT NULL,
	number INTEGER NOT NULL,
	stage_count INTEGER NOT NULL,
	title VARCHAR(140) NOT NULL,
	amount_toman BIGINT NOT NULL,
	version INTEGER NOT NULL,
	revision_requests INTEGER NOT NULL,
	status VARCHAR(24) NOT NULL,
	preview_key VARCHAR(32) NOT NULL,
	archive_key VARCHAR(32) NOT NULL,
	deadline DATETIME,
	receipt_key VARCHAR(32),
	bank_reference VARCHAR(100),
	website_checkout BOOLEAN DEFAULT 0 NOT NULL,
	gateway_authority VARCHAR(36),
	gateway_reference VARCHAR(36),
	verified_at DATETIME,
	PRIMARY KEY (id),
	CONSTRAINT uq_payment_stage_number UNIQUE (project_id, number),
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
	FOREIGN KEY(delivery_id) REFERENCES project_deliveries (id) ON DELETE RESTRICT,
	UNIQUE (bank_reference)
);

CREATE UNIQUE INDEX ix_payment_stages_gateway_authority ON payment_stages (gateway_authority);

CREATE UNIQUE INDEX ix_payment_stages_gateway_reference ON payment_stages (gateway_reference);

CREATE INDEX ix_payment_stages_project_id ON payment_stages (project_id);

CREATE TABLE project_delivery_files (
	id VARCHAR(36) NOT NULL,
	delivery_id VARCHAR(36) NOT NULL,
	stored_key VARCHAR(64) NOT NULL,
	original_name VARCHAR(200) NOT NULL,
	mime_type VARCHAR(120) NOT NULL,
	size_bytes BIGINT NOT NULL,
	source_platform VARCHAR(16) NOT NULL,
	source_file_id TEXT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(delivery_id) REFERENCES project_deliveries (id) ON DELETE CASCADE,
	UNIQUE (stored_key)
);

CREATE INDEX ix_project_delivery_files_delivery_id ON project_delivery_files (delivery_id);
