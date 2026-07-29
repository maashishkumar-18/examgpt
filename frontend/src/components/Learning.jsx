import React, { useState, useEffect, useCallback } from 'react';
import {
  getTopics,
  startLearning,
  askQuestion,
  switchConcept,
  endLearning,
  getSessionState,
  recordEvent,
  getExamReadyAnswers,
  generateQuiz,
  submitQuiz,
} from '../api';

function Learning({ onTopicCompleted, onAllTopicsDone }) {
  const [topics, setTopics] = useState([]);
  const [selectedTopicId, setSelectedTopicId] = useState('');
  const [selectedConceptId, setSelectedConceptId] = useState('');
  const [session, setSession] = useState(null);
  const [explanation, setExplanation] = useState(null); // { context_aware, simple_explanation } for the current concept
  const [conversation, setConversation] = useState([]); // followup turns, each { query, context_aware, simple_explanation }
  const [query, setQuery] = useState('');
  const [marks, setMarks] = useState('');
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [banner, setBanner] = useState(null);

  const loadTopics = useCallback(() => {
    return getTopics().then((res) => {
      setTopics(res.data || []);
      return res.data || [];
    }).catch(() => []);
  }, []);

  useEffect(() => {
    loadTopics().then((loadedTopics) => {
      getSessionState()
        .then((res) => {
          const s = res.data;
          setSession(s);
          setSelectedTopicId(s.topic_id);
          setSelectedConceptId(s.concept_id);
          if (s.concept_id) {
            switchConcept(s.concept_id).then((r) => setExplanation(r.data.explanation)).catch(() => {});
          }
        })
        .catch(() => {
          const firstIncomplete = loadedTopics.find((t) => t.concepts.some((c) => !c.is_understood));
          if (firstIncomplete) {
            setSelectedTopicId(firstIncomplete.topic_id);
            const nextConcept = firstIncomplete.concepts.find((c) => !c.is_understood);
            if (nextConcept) setSelectedConceptId(nextConcept.concept_id);
          }
        });
    });
  }, []);

  const selectedTopic = topics.find((t) => t.topic_id === selectedTopicId);
  const marksValue = marks ? parseInt(marks, 10) : undefined;

  const handleTopicChange = (topicId) => {
    setSelectedTopicId(topicId);
    const topic = topics.find((t) => t.topic_id === topicId);
    const nextConcept = topic?.concepts.find((c) => !c.is_understood) || topic?.concepts[0];
    setSelectedConceptId(nextConcept?.concept_id || '');
  };

  const handleStart = async () => {
    if (!selectedTopicId || !selectedConceptId) return;
    setStarting(true);
    setBanner(null);
    try {
      if (session) {
        await endLearning();
      }
      const res = await startLearning({ topic_id: selectedTopicId, concept_id: selectedConceptId, marks: marksValue });
      setSession(res.data);
      setExplanation(res.data.explanation);
      setConversation([]);
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to start session');
    }
    setStarting(false);
  };

  const handleAsk = async () => {
    if (!query.trim()) return;
    setLoading(true);
    try {
      const res = await askQuestion(query, marksValue);
      setConversation((prev) => [
        ...prev,
        { query: res.data.query, context_aware: res.data.context_aware, simple_explanation: res.data.simple_explanation },
      ]);
      setQuery('');
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to get answer');
    }
    setLoading(false);
  };

  const handleUnderstood = async () => {
    setLoading(true);
    try {
      const res = await recordEvent({ event_type: 'ConceptUnderstood', topic_id: selectedTopicId });
      const updatedTopics = await loadTopics();

      if (res.data.next_concept) {
        setSelectedConceptId(res.data.next_concept.concept_id);
        const switched = await switchConcept(res.data.next_concept.concept_id);
        setExplanation(switched.data.explanation);
        setConversation([]);
        setBanner(null);
      } else if (res.data.topic_completed) {
        await endLearning();
        setSession(null);
        setExplanation(null);
        setConversation([]);
        if (onTopicCompleted) await onTopicCompleted();

        const nextTopic = updatedTopics.find(
          (t) => t.topic_id !== selectedTopicId && t.concepts.some((c) => !c.is_understood)
        );
        if (nextTopic) {
          setBanner(`🎉 "${selectedTopic?.topic_name}" complete! Pick your next topic below.`);
          setSelectedTopicId(nextTopic.topic_id);
          const nextConcept = nextTopic.concepts.find((c) => !c.is_understood) || nextTopic.concepts[0];
          setSelectedConceptId(nextConcept?.concept_id || '');
        } else {
          setBanner(`🎉 "${selectedTopic?.topic_name}" complete! All topics done.`);
          if (onAllTopicsDone) onAllTopicsDone();
        }
      }
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to mark concept understood');
    }
    setLoading(false);
  };

  return (
    <div>
      <h1>Learning</h1>

      {banner && (
        <div style={{ marginTop: '16px', padding: '12px 16px', backgroundColor: '#d4edda', borderRadius: '8px', color: '#155724' }}>
          {banner}
        </div>
      )}

      <div style={{ marginTop: '20px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
        <h3>Choose a Topic & Concept</h3>
        <select value={selectedTopicId} onChange={(e) => handleTopicChange(e.target.value)}>
          <option value="">Select a topic…</option>
          {topics.map((t) => (
            <option key={t.topic_id} value={t.topic_id}>
              {t.topic_name} ({t.concepts.filter((c) => c.is_understood).length}/{t.concepts.length})
            </option>
          ))}
        </select>

        <select
          value={selectedConceptId}
          onChange={(e) => setSelectedConceptId(e.target.value)}
          disabled={!selectedTopic}
          style={{ marginLeft: '8px' }}
        >
          <option value="">Select a concept…</option>
          {selectedTopic?.concepts.map((c) => (
            <option key={c.concept_id} value={c.concept_id}>
              {c.is_understood ? '✓ ' : ''}{c.concept_name}
            </option>
          ))}
        </select>

        <button
          onClick={handleStart}
          disabled={starting || !selectedTopicId || !selectedConceptId}
          style={{ marginLeft: '8px' }}
        >
          {starting ? 'Starting...' : session ? 'Switch to This Concept' : 'Start Learning'}
        </button>

        <div style={{ marginTop: '10px' }}>
          <label style={{ fontSize: '13px', color: '#666' }}>
            Answer as a{' '}
            <input
              type="number" min="1" max="100" value={marks}
              onChange={(e) => setMarks(e.target.value)}
              placeholder="—"
              style={{ width: '50px', padding: '2px 4px' }}
            />
            {' '}-mark question (optional — leave blank for a standard-length answer)
          </label>
        </div>
      </div>

      {explanation && (
        <>
          <DualAnswerCard title="Initial Explanation" contextAware={explanation.context_aware} simple={explanation.simple_explanation} />

          {conversation.map((turn, i) => (
            <div key={i} style={{ marginTop: '16px' }}>
              <div style={{ padding: '8px 16px', backgroundColor: '#f0f0f0', borderRadius: '8px', fontStyle: 'italic' }}>
                You asked: {turn.query}
              </div>
              <DualAnswerCard contextAware={turn.context_aware} simple={turn.simple_explanation} />
            </div>
          ))}

          <div style={{ marginTop: '20px' }}>
            <textarea
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Ask a follow-up question..."
              rows={3}
              style={{ width: '100%', padding: '8px' }}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); handleAsk(); } }}
            />
            <button onClick={handleAsk} disabled={loading || !query.trim()} style={{ marginTop: '8px' }}>
              {loading ? 'Thinking...' : 'Ask'}
            </button>
          </div>

          <ExamReadyAnswers topicId={selectedTopicId} conceptId={selectedConceptId} marks={marksValue} />

          <QuizPanel topicId={selectedTopicId} conceptId={selectedConceptId} />

          <div style={{ marginTop: '24px', textAlign: 'center' }}>
            <button
              onClick={handleUnderstood}
              disabled={loading}
              style={{ padding: '12px 24px', backgroundColor: '#4caf50', color: '#fff', border: 'none', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer' }}
            >
              ✅ Understood this concept — move to next concept
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function ExamReadyAnswers({ topicId, conceptId, marks }) {
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [shown, setShown] = useState(false);

  // Collapse back to the button whenever the concept changes, so a stale
  // answer for the previous concept is never shown under a new heading.
  useEffect(() => { setShown(false); setResult(null); }, [topicId, conceptId]);

  const handleShow = async () => {
    setShown(true);
    setLoading(true);
    try {
      const res = await getExamReadyAnswers(topicId, conceptId, marks);
      setResult(res.data);
    } catch (err) {
      setResult({ has_sample_questions: false, message: err.response?.data?.detail || 'Failed to load exam-ready answers.' });
    }
    setLoading(false);
  };

  if (!shown) {
    return (
      <div style={{ marginTop: '16px' }}>
        <button onClick={handleShow} style={{ padding: '8px 16px' }}>
          📄 Show exam-ready answers from your uploaded PYQs/assignments
        </button>
      </div>
    );
  }

  return (
    <div style={{ marginTop: '16px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px', border: '1px solid #e94560' }}>
      <h3 style={{ marginTop: 0 }}>📄 Exam-Ready Answers</h3>
      {loading ? (
        <p>Searching your uploaded sample questions…</p>
      ) : !result?.has_sample_questions ? (
        <p style={{ color: '#888' }}>{result?.message || 'No sample questions found for this concept.'}</p>
      ) : (
        <>
          <div style={{ fontSize: '13px', color: '#666', marginBottom: '8px' }}>
            <strong>Found in your uploads:</strong>
            <ul>{result.questions.map((q, i) => <li key={i}>{q}</li>)}</ul>
          </div>
          <div style={{ whiteSpace: 'pre-wrap' }}>{result.answer}</div>
          {result.citations?.length > 0 && (
            <div style={{ marginTop: '12px', fontSize: '12px', color: '#888' }}>
              <strong>Sources:</strong>
              {result.citations.map((c, i) => <span key={i} style={{ marginLeft: '8px' }}>{c.formatted}</span>)}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function QuizPanel({ topicId, conceptId }) {
  const [quiz, setQuiz] = useState(null);
  const [answers, setAnswers] = useState({}); // { questionIndex: optionIndex }
  const [graded, setGraded] = useState(null); // { correctCount, total } once submitted
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);

  useEffect(() => { setOpen(false); setQuiz(null); setAnswers({}); setGraded(null); }, [topicId, conceptId]);

  const handleGenerate = async () => {
    setOpen(true);
    setLoading(true);
    setQuiz(null);
    setAnswers({});
    setGraded(null);
    try {
      const res = await generateQuiz(topicId, conceptId, 5);
      setQuiz(res.data);
    } catch (err) {
      setQuiz({ questions: [], message: err.response?.data?.detail || 'Failed to generate quiz.' });
    }
    setLoading(false);
  };

  const handleAnswer = (qIndex, optIndex) => {
    if (graded) return;
    setAnswers((prev) => ({ ...prev, [qIndex]: optIndex }));
  };

  const handleSubmit = async () => {
    const scores = quiz.questions.map((q, i) => (answers[i] === q.correct_index ? 1.0 : 0.0));
    const correctCount = scores.filter((s) => s === 1.0).length;
    setGraded({ correctCount, total: quiz.questions.length });
    try {
      await submitQuiz({ topic_id: topicId, scores });
    } catch (err) {
      alert(err.response?.data?.detail || 'Failed to submit quiz score');
    }
  };

  if (!open) {
    return (
      <div style={{ marginTop: '12px' }}>
        <button onClick={handleGenerate} style={{ padding: '8px 16px' }}>
          🧠 Take a quick quiz on this topic
        </button>
      </div>
    );
  }

  return (
    <div style={{ marginTop: '16px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px', border: '1px solid #4caf50' }}>
      <h3 style={{ marginTop: 0 }}>🧠 Quiz</h3>
      {loading ? (
        <p>Generating quiz from your study material…</p>
      ) : !quiz?.questions?.length ? (
        <p style={{ color: '#888' }}>{quiz?.message || 'Could not generate a quiz for this topic.'}</p>
      ) : (
        <>
          {quiz.questions.map((q, qi) => (
            <div key={qi} style={{ marginBottom: '16px' }}>
              <div style={{ fontWeight: 'bold', marginBottom: '6px' }}>{qi + 1}. {q.question}</div>
              {q.options.map((opt, oi) => {
                const isSelected = answers[qi] === oi;
                const isCorrect = graded && oi === q.correct_index;
                const isWrongSelected = graded && isSelected && oi !== q.correct_index;
                return (
                  <label
                    key={oi}
                    style={{
                      display: 'block', padding: '6px 10px', marginBottom: '4px', borderRadius: '4px',
                      cursor: graded ? 'default' : 'pointer',
                      backgroundColor: isCorrect ? '#d4edda' : isWrongSelected ? '#f8d7da' : isSelected ? '#e3f2fd' : '#f5f5f5',
                    }}
                  >
                    <input type="radio" name={`q-${qi}`} checked={isSelected} onChange={() => handleAnswer(qi, oi)} disabled={!!graded} />
                    {' '}{opt}
                  </label>
                );
              })}
              {graded && (
                <div style={{ fontSize: '13px', color: '#666', marginTop: '4px' }}>💡 {q.explanation}</div>
              )}
            </div>
          ))}

          {!graded ? (
            <button
              onClick={handleSubmit}
              disabled={Object.keys(answers).length < quiz.questions.length}
              style={{ padding: '10px 20px', backgroundColor: '#4caf50', color: '#fff', border: 'none', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer' }}
            >
              Submit Quiz
            </button>
          ) : (
            <div style={{ fontWeight: 'bold' }}>
              Score: {graded.correctCount}/{graded.total} — mastery updated.
            </div>
          )}
        </>
      )}
    </div>
  );
}

function DualAnswerCard({ title, contextAware, simple }) {
  return (
    <div style={{ marginTop: '12px' }}>
      {title && <h3>{title}</h3>}
      <div style={{ display: 'flex', gap: '16px', flexWrap: 'wrap' }}>
        <AnswerPanel label="🎯 Context-Aware" answer={contextAware} />
        <AnswerPanel label="💡 Simple Explanation" answer={simple} />
      </div>
    </div>
  );
}

function formatDuration(seconds) {
  if (seconds == null) return null;
  if (seconds < 60) return 'less than a minute';
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'}`;
  const hours = Math.round(minutes / 60);
  return `${hours} hour${hours === 1 ? '' : 's'}`;
}

// Builds a specific, actionable message for a failed generation call
// (e.g. LLM provider rate limit) so it isn't shown as a vague empty
// answer or confused with "no relevant material found".
function errorMessageFor(answer) {
  if (!answer?.error_type) return null;

  if (answer.error_type === 'rate_limited') {
    if (answer.is_daily_quota) {
      // The provider's retry_after_seconds for a daily quota is just its
      // standard short backoff hint, not the real reset time — showing
      // it as "retry in 20 seconds" would be misleading, so we give an
      // honest upper bound instead.
      return '⏳ The AI service has hit its daily usage quota. This typically resets within 24 hours — please try again later.';
    }
    const duration = formatDuration(answer.retry_after_seconds);
    return duration
      ? `⏳ The AI service is rate-limited. Please try again in about ${duration}.`
      : '⏳ The AI service is rate-limited. Please try again in a few minutes.';
  }
  if (answer.error_type === 'credential_error') {
    return '⚠️ The AI service is not configured correctly. Please contact your administrator.';
  }
  if (answer.error_type === 'timeout') {
    return '⏱️ The AI service took too long to respond. Please try again.';
  }
  return '⚠️ The AI service is temporarily unavailable. Please try again.';
}

function AnswerPanel({ label, answer }) {
  const errorMessage = errorMessageFor(answer);
  return (
    <div style={{ flex: '1 1 320px', padding: '16px', backgroundColor: '#fff', borderRadius: '8px' }}>
      <div style={{ fontWeight: 'bold', marginBottom: '8px' }}>{label}</div>
      {errorMessage ? (
        <div style={{ padding: '10px 12px', backgroundColor: '#fff3cd', borderRadius: '6px', color: '#856404' }}>
          {errorMessage}
        </div>
      ) : (
        <div style={{ whiteSpace: 'pre-wrap' }}>{answer?.answer}</div>
      )}
      {!errorMessage && answer?.citations?.length > 0 && (
        <div style={{ marginTop: '12px', fontSize: '12px', color: '#888' }}>
          <strong>Sources:</strong>
          {answer.citations.map((c, i) => (
            <span key={i} style={{ marginLeft: '8px' }}>{c.formatted}</span>
          ))}
        </div>
      )}
    </div>
  );
}

export default Learning;
