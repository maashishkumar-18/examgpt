import axios from 'axios';

const api = axios.create({
  baseURL: '/api/v1',
  headers: { 'Content-Type': 'application/json' },
});

// ── Exams ──────────────────────────────────────────────
// An Exam is a self-contained exam-prep pipeline (its own documents,
// plan, self-assessment, progress, revision) — like a chat thread. At
// most one is active at a time; every other call below implicitly
// operates on whichever Exam is currently active.

export const listExams = () => api.get('/exams');
export const createExam = (title) => api.post('/exams', { title });
export const activateExam = (examId) => api.put(`/exams/${examId}/activate`);
export const getExamPattern = (examId) => api.get(`/exams/${examId}/pattern`);
export const setExamPattern = (examId, data) => api.put(`/exams/${examId}/pattern`, data);
export const getActiveExam = () =>
  listExams().then((res) => (res.data || []).find((e) => e.is_active) || null);

// ── Documents ──────────────────────────────────────────

export const uploadDocument = (file, courseName, chapterTitle, documentType = 'study_material') => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('course_name', courseName);
  formData.append('chapter_title', chapterTitle);
  formData.append('document_type', documentType);
  return api.post('/documents/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
};

export const getDocumentStatus = (docId) => api.get(`/documents/${docId}/status`);
export const getDocument = (docId) => api.get(`/documents/${docId}`);
export const listDocuments = (params) => api.get('/documents', { params });
export const deleteDocument = (docId) => api.delete(`/documents/${docId}`);

// ── Learning ───────────────────────────────────────────

export const startLearning = (data) => api.post('/learning/start', data);
export const askQuestion = (query, marks) => api.post('/learning/ask', { query, marks: marks || undefined });
export const switchMode = (mode) => api.put('/learning/mode', { mode });
export const switchConcept = (conceptId, marks) => api.put('/learning/concept', { concept_id: conceptId, marks: marks || undefined });
export const submitQuiz = (data) => api.post('/learning/quiz', data);
export const generateQuiz = (topicId, conceptId, numQuestions = 5) =>
  api.post('/learning/quiz/generate', { topic_id: topicId, concept_id: conceptId || undefined, num_questions: numQuestions });
export const getExamReadyAnswers = (topicId, conceptId, marks) =>
  api.get('/learning/exam-ready-answers', { params: { topic_id: topicId, concept_id: conceptId || undefined, marks: marks || undefined } });
export const recordEvent = (data) => api.post('/learning/events', data);
export const getSessionState = () => api.get('/learning/session');
export const endLearning = () => api.post('/learning/end');

// ── Planner ────────────────────────────────────────────

export const generatePlan = (data) => api.post('/planner/generate', data || {});
export const getPlan = () => api.get('/planner');
export const getTodayTasks = () => api.get('/planner/today');
export const getNextTopic = () => api.get('/planner/next');
export const getTopics = () => api.get('/planner/topics');
export const getPlanProgress = () => api.get('/planner/progress');
export const completeTask = (topicId) => api.post(`/planner/tasks/${topicId}/complete`);
export const skipTask = (topicId) => api.post(`/planner/tasks/${topicId}/skip`);
export const regeneratePlan = () => api.post('/planner/regenerate');
export const getSelfAssessmentQuestions = () => api.get('/planner/self-assessment');
export const submitSelfAssessment = (answers) => api.post('/planner/self-assessment', { answers });
export const skipSelfAssessment = () => api.post('/planner/self-assessment/skip');

// ── Revision ───────────────────────────────────────────

export const generateRevisionPack = (data) => api.post('/revision/pack', data);
export const generateFlashcards = (data) => api.post('/revision/flashcards', data);
export const generateKeywords = (topicIds) => api.post('/revision/keywords', { topic_ids: topicIds });
export const listRevisionPacks = (params) => api.get('/revision/packs', { params });

// ── Progress ───────────────────────────────────────────

export const getDashboard = () => api.get('/progress/dashboard');
export const getSummary = () => api.get('/progress/summary');
export const getMastery = () => api.get('/progress/mastery');
export const getActivity = () => api.get('/progress/activity');
export const getStreaks = () => api.get('/progress/streaks');

// ── Profile ────────────────────────────────────────────

export const getProfile = () => api.get('/profile');
export const updateProfile = (data) => api.put('/profile', data);

// ── BFF Dashboard ──────────────────────────────────────

export const getHomeDashboard = () => api.get('/dashboard');

export default api;