/**
 * Writes to the API: one function per action. Each returns the server's reply as it came; the store turns it
 * into the screens' shapes and decides what the person sees.
 */
import { ApiError, client, unwrap, type Schemas } from "../lib/api";

/**
 * Runs a create with an `Idempotency-Key`, and once more with the same key when the connection dropped before
 * the answer came. The server does the work once and gives the second request the first one's reply, so a retry
 * can never add a second task or send a second message.
 */
async function once<T>(send: (params: { header: { "Idempotency-Key": string } }) => Promise<T>): Promise<T> {
  const params = { header: { "Idempotency-Key": crypto.randomUUID() } };
  try {
    return await send(params);
  } catch (error) {
    if (error instanceof ApiError && error.status === 0) return send(params);
    throw error;
  }
}

// Tasks

export const createTask = (body: Schemas["TaskCreate"]) => once((params) => unwrap(client.POST("/api/v1/tasks", { params, body })));

export const actOnTask = (taskId: string, body: Schemas["TaskActionIn"]) =>
  unwrap(client.POST("/api/v1/tasks/{task_id}/actions", { params: { path: { task_id: taskId } }, body }));

export const updateTask = (taskId: string, body: Schemas["TaskUpdate"]) =>
  unwrap(client.PATCH("/api/v1/tasks/{task_id}", { params: { path: { task_id: taskId } }, body }));

export const handOffTask = (taskId: string, body: Schemas["TaskHandoffIn"]) =>
  unwrap(client.POST("/api/v1/tasks/{task_id}/handoff", { params: { path: { task_id: taskId } }, body }));

export const runTaskAgain = (taskId: string, body: Schemas["TaskAgainIn"]) =>
  unwrap(client.POST("/api/v1/tasks/{task_id}/again", { params: { path: { task_id: taskId } }, body }));

export const decideApproval = (approvalId: string, body: Schemas["DecisionIn"]) =>
  once((params) =>
    unwrap(client.POST("/api/v1/approvals/{approval_id}/decision", { params: { ...params, path: { approval_id: approvalId } }, body })),
  );

// Files

/** Reserves a place for a file. Its bytes then go to `upload.url` (see `lib/files.ts`). */
export const startFile = (body: Schemas["FileStart"]) => unwrap(client.POST("/api/v1/files", { body }));

/** Says that the bytes are sent. Answers when the file is checked: `ready`, or `rejected` with the reason. */
export const completeFile = (fileId: string) =>
  unwrap(client.POST("/api/v1/files/{file_id}/complete", { params: { path: { file_id: fileId } } }));

/** An address the file can be fetched from for a few minutes: to look at in the browser, or as a download. */
export const fileLink = (fileId: string, view: boolean) =>
  unwrap(client.GET("/api/v1/files/{file_id}/link", { params: { path: { file_id: fileId }, query: { view } } }));

/** What a workbook, a document, a text file or an email holds, as data to draw. A PDF or an image has none: fetch its bytes. */
export const filePreview = (fileId: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/files/{file_id}/preview", { params: { path: { file_id: fileId } }, signal }));

/** Begins connecting an integration. The answer is where to send the browser: the provider's sign-in. */
export const connectIntegration = (id: string) =>
  unwrap(client.POST("/api/v1/integrations/{integration_id}/connect", { params: { path: { integration_id: id } } }));

export const disconnectIntegration = (id: string) =>
  unwrap(client.POST("/api/v1/integrations/{integration_id}/disconnect", { params: { path: { integration_id: id } } }));

/** A new code to pair the office computer with. It ends the code that was given before. */
export const newPairingCode = () => unwrap(client.POST("/api/v1/devices/pairing-code"));

export const removeDevice = (id: string) => unwrap(client.DELETE("/api/v1/devices/{device_id}", { params: { path: { device_id: id } } }));

/** Takes back a file that was uploaded and not attached. */
export const discardFile = (fileId: string) => unwrap(client.DELETE("/api/v1/files/{file_id}", { params: { path: { file_id: fileId } } }));

export const attachFiles = (taskId: string, fileIds: string[]) =>
  unwrap(client.POST("/api/v1/tasks/{task_id}/files", { params: { path: { task_id: taskId } }, body: { fileIds } }));

export const removeTaskFile = (taskId: string, fileId: string) =>
  unwrap(client.DELETE("/api/v1/tasks/{task_id}/files/{file_id}", { params: { path: { task_id: taskId, file_id: fileId } } }));

// Notifications. They are the signed-in person's own: nobody else's change with these.

/** Marks these as read, or all of them. Answers with how many are still unread. */
export const readNotifications = (ids: string[] | null) => unwrap(client.POST("/api/v1/notifications/read", { body: { ids } }));

/** Switches one kind of news on or off for the person, in Opsdesk or by email. Answers with all their choices. */
export const chooseNotification = (body: Schemas["ChoiceIn"]) => unwrap(client.PUT("/api/v1/notifications/preferences", { body }));

// Knowledge

export const createNote = (body: Schemas["NoteCreate"]) => unwrap(client.POST("/api/v1/knowledge", { body }));

export const updateNote = (noteId: string, body: Schemas["NoteUpdate"]) =>
  unwrap(client.PATCH("/api/v1/knowledge/{note_id}", { params: { path: { note_id: noteId } }, body }));

/** A person's answer to a note an agent suggested. */
export const decideNote = (noteId: string, approve: boolean) =>
  unwrap(client.POST("/api/v1/knowledge/{note_id}/decision", { params: { path: { note_id: noteId } }, body: { approve } }));

export const removeNote = (noteId: string) =>
  unwrap(client.DELETE("/api/v1/knowledge/{note_id}", { params: { path: { note_id: noteId } } }));

// Skills

export const createSkill = (body: Schemas["SkillCreate"]) => unwrap(client.POST("/api/v1/skills", { body }));

export const updateSkill = (skillId: string, body: Schemas["SkillUpdate"]) =>
  unwrap(client.PATCH("/api/v1/skills/{skill_id}", { params: { path: { skill_id: skillId } }, body }));

export const removeSkill = (skillId: string) =>
  unwrap(client.DELETE("/api/v1/skills/{skill_id}", { params: { path: { skill_id: skillId } } }));

// MCP servers

/** Adds a server by its address. The server is asked what it offers, so this takes a moment. */
export const addServer = (body: Schemas["ServerCreate"]) => unwrap(client.POST("/api/v1/mcp-servers", { body }));

export const updateServer = (serverId: string, body: Schemas["ServerUpdate"]) =>
  unwrap(client.PATCH("/api/v1/mcp-servers/{server_id}", { params: { path: { server_id: serverId } }, body }));

/** Asks the server again what it offers. */
export const checkServer = (serverId: string) =>
  unwrap(client.POST("/api/v1/mcp-servers/{server_id}/check", { params: { path: { server_id: serverId } } }));

/** Begins signing in to a server. The answer is where to send the browser. */
export const beginServerSignIn = (serverId: string) =>
  unwrap(client.POST("/api/v1/mcp-servers/{server_id}/sign-in", { params: { path: { server_id: serverId } } }));

/** Ends the sign-in with what the server's sign-in page sent the browser back with. */
export const endServerSignIn = (answer: string) => unwrap(client.POST("/api/v1/mcp-servers/sign-in", { body: { answer } }));

export const removeServer = (serverId: string) =>
  unwrap(client.DELETE("/api/v1/mcp-servers/{server_id}", { params: { path: { server_id: serverId } } }));

/** Deletes the company of this session, with everything it owns. `name`: the company's name as the person typed it. */
export const deleteCompany = (name: string) => unwrap(client.POST("/api/v1/company/delete", { body: { name } }));

// Improvements agents suggested

/** A person's answer to something an agent said should change. */
export const decideImprovement = (improvementId: string, body: Schemas["ImprovementDecision"]) =>
  unwrap(client.POST("/api/v1/improvements/{improvement_id}/decision", { params: { path: { improvement_id: improvementId } }, body }));

// Teams the designer proposed

export const updateTeamPlan = (planId: string, body: Schemas["TeamPlanUpdate"]) =>
  unwrap(client.PATCH("/api/v1/team-plans/{plan_id}", { params: { path: { plan_id: planId } }, body }));

/** Approves the version a person read: its agents are created. */
export const createTeam = (planId: string, version: number) =>
  once((params) =>
    unwrap(client.POST("/api/v1/team-plans/{plan_id}/create", { params: { ...params, path: { plan_id: planId } }, body: { version } })),
  );

/** Saves the whole chart of who reports to whom, creates its new agents, and switches the hierarchy on or off. */
export const saveHierarchy = (body: Schemas["HierarchyIn"]) => once((params) => unwrap(client.POST("/api/v1/hierarchy", { params, body })));

// Flows

export const createFlow = (body: Schemas["FlowIn"]) => once((params) => unwrap(client.POST("/api/v1/flows", { params, body })));

export const updateFlow = (flowId: string, body: Schemas["FlowUpdate"]) =>
  unwrap(client.PUT("/api/v1/flows/{flow_id}", { params: { path: { flow_id: flowId } }, body }));

export const removeFlow = (flowId: string) => unwrap(client.DELETE("/api/v1/flows/{flow_id}", { params: { path: { flow_id: flowId } } }));

// Repeating tasks

export const createSchedule = (body: Schemas["ScheduleCreate"]) =>
  once((params) => unwrap(client.POST("/api/v1/schedules", { params, body })));

export const updateSchedule = (scheduleId: string, body: Schemas["ScheduleUpdate"]) =>
  unwrap(client.PATCH("/api/v1/schedules/{schedule_id}", { params: { path: { schedule_id: scheduleId } }, body }));

export const deleteSchedule = (scheduleId: string) =>
  unwrap(client.DELETE("/api/v1/schedules/{schedule_id}", { params: { path: { schedule_id: scheduleId } } }));

export const runSchedule = (scheduleId: string) =>
  once((params) =>
    unwrap(client.POST("/api/v1/schedules/{schedule_id}/run", { params: { ...params, path: { schedule_id: scheduleId } } })),
  );

// Chats

export const sendChatMessage = (chatId: string | null, body: Schemas["ChatSend"]) =>
  once((params) =>
    chatId === null
      ? unwrap(client.POST("/api/v1/chats", { params, body }))
      : unwrap(client.POST("/api/v1/chats/{chat_id}/messages", { params: { ...params, path: { chat_id: chatId } }, body })),
  );

export const deleteChat = (chatId: string) => unwrap(client.DELETE("/api/v1/chats/{chat_id}", { params: { path: { chat_id: chatId } } }));

export const renameChat = (chatId: string, title: string) =>
  unwrap(client.PATCH("/api/v1/chats/{chat_id}", { params: { path: { chat_id: chatId } }, body: { title } }));

const answer = (chatId: string, messageId: string) => ({ params: { path: { chat_id: chatId, message_id: messageId } } });

/** Stops an answer that is being written. What was written stays. */
export const stopChatAnswer = (chatId: string, messageId: string) =>
  unwrap(client.POST("/api/v1/chats/{chat_id}/messages/{message_id}/stop", answer(chatId, messageId)));

/** Asks again for an answer that failed or was stopped. */
export const retryChatAnswer = (chatId: string, messageId: string) =>
  unwrap(client.POST("/api/v1/chats/{chat_id}/messages/{message_id}/retry", answer(chatId, messageId)));

const change = (chatId: string, changeId: string) => ({ params: { path: { chat_id: chatId, change_id: changeId } } });

/** Does a change the assistant proposed, as the person who confirms it. Confirming twice does it once. */
export const confirmChatChange = (chatId: string, changeId: string) =>
  unwrap(client.POST("/api/v1/chats/{chat_id}/changes/{change_id}/confirm", change(chatId, changeId)));

/** Says no to a proposed change. Nothing was changed, and nothing will be. */
export const dismissChatChange = (chatId: string, changeId: string) =>
  unwrap(client.POST("/api/v1/chats/{chat_id}/changes/{change_id}/dismiss", change(chatId, changeId)));

// Agents

export const createAgent = (body: Schemas["AgentCreate"]) => once((params) => unwrap(client.POST("/api/v1/agents", { params, body })));

export const updateAgent = (agentId: string, body: Schemas["AgentUpdate"]) =>
  unwrap(client.PATCH("/api/v1/agents/{agent_id}", { params: { path: { agent_id: agentId } }, body }));

export const orderAgents = (agentIds: string[]) => unwrap(client.PUT("/api/v1/agents/order", { body: { agentIds } }));

// Company

export const updateCompany = (body: Schemas["CompanyUpdate"]) => unwrap(client.PATCH("/api/v1/company", { body }));

export const addDepartment = (name: string) => unwrap(client.POST("/api/v1/departments", { body: { name } }));

export const renameDepartment = (departmentId: string, name: string) =>
  unwrap(client.PATCH("/api/v1/departments/{department_id}", { params: { path: { department_id: departmentId } }, body: { name } }));

export const removeDepartment = (departmentId: string) =>
  unwrap(client.DELETE("/api/v1/departments/{department_id}", { params: { path: { department_id: departmentId } } }));

export const updateSettings = (body: Schemas["SettingsUpdate"]) => unwrap(client.PATCH("/api/v1/settings", { body }));

export const addApprovalRule = (body: Schemas["ApprovalRuleCreate"]) =>
  once((params) => unwrap(client.POST("/api/v1/settings/approval-rules", { params, body })));

export const removeApprovalRule = (ruleId: string, version: number) =>
  unwrap(client.DELETE("/api/v1/settings/approval-rules/{rule_id}", { params: { path: { rule_id: ruleId }, query: { version } } }));

// AI providers. The server keeps a key encrypted and never sends it back: both answer with every provider's state.

export const saveProviderKey = (provider: Schemas["ModelProvider"], key: string) =>
  unwrap(client.PUT("/api/v1/providers/{provider}/key", { params: { path: { provider } }, body: { key } }));

export const removeProviderKey = (provider: Schemas["ModelProvider"]) =>
  unwrap(client.DELETE("/api/v1/providers/{provider}/key", { params: { path: { provider } } }));
