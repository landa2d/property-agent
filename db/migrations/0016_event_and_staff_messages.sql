-- Messages that do not come from the tenant (D38).
--
-- 'event': a notice the system adds to a conversation when something changed outside it (the
-- owner answered), so the agent can tell the tenant. 'staff': a reply a person from the
-- management team writes to a case handed to them. Neither is ever typed by the tenant.
ALTER TABLE messages DROP CONSTRAINT messages_role_check;
ALTER TABLE messages ADD CONSTRAINT messages_role_check
    CHECK (role IN ('user', 'assistant', 'event', 'staff'));

-- The agent role may store the tenant's words, its replies and system notices, never a
-- message in the name of the management team (only the admin role writes those).
CREATE POLICY agent_message_roles ON messages AS RESTRICTIVE FOR INSERT TO agent_app
    WITH CHECK (role IN ('user', 'assistant', 'event'));
