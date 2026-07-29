import React, { useState, useEffect } from 'react';
import { getHomeDashboard } from '../api';

function Dashboard({ profile, onNavigate, pages }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getHomeDashboard()
      .then((res) => setData(res.data))
      .catch(console.error)
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div>Loading dashboard...</div>;
  if (!data) return <div>Failed to load dashboard.</div>;

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h1>Welcome back, {profile?.display_name || 'Student'}</h1>
        <button
          onClick={() => onNavigate(pages.study)}
          style={{ padding: '10px 20px', backgroundColor: '#e94560', color: '#fff', border: 'none', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer' }}
        >
          {data.active_session ? 'Resume Studying →' : 'Continue Studying →'}
        </button>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '16px', marginTop: '20px' }}>
        <StatCard label="Completion" value={`${data.completion_percentage}%`} />
        <StatCard label="Avg Mastery" value={`${(data.average_mastery * 100).toFixed(0)}%`} />
        <StatCard label="Study Hours" value={`${data.total_hours}h`} />
        <StatCard label="Streak" value={`${data.current_streak} days`} />
      </div>

      {data.active_session && (
        <div style={{ marginTop: '24px', padding: '16px', backgroundColor: '#e3f2fd', borderRadius: '8px' }}>
          <h3>📚 Active Session</h3>
          <p>Topic: {data.active_session.topic_name}</p>
          <p>Mode: {data.active_session.mode}</p>
        </div>
      )}

      <div style={{ marginTop: '24px' }}>
        <h3>📅 Today's Tasks</h3>
        {data.today_tasks?.length > 0 ? (
          <ul>
            {data.today_tasks.map((task) => (
              <li key={task.topic_id}>
                {task.topic_name || task.topic_id} — Mastery: {(task.mastery * 100).toFixed(0)}%
              </li>
            ))}
          </ul>
        ) : (
          <p>No tasks scheduled for today.</p>
        )}
      </div>

      <div style={{ marginTop: '24px' }}>
        <h3>⚠️ Needs Attention</h3>
        {data.overdue_revisions?.length > 0 && (
          <div>
            <p><strong>Overdue Revisions:</strong></p>
            <ul>
              {data.overdue_revisions.map((t) => (
                <li key={t.topic_id}>{t.topic_name} (mastery: {(t.mastery * 100).toFixed(0)}%)</li>
              ))}
            </ul>
          </div>
        )}
        {data.weak_topics?.length > 0 && (
          <div>
            <p><strong>Weak Topics:</strong></p>
            <ul>
              {data.weak_topics.map((t) => (
                <li key={t.topic_id}>{t.topic_name} (mastery: {(t.mastery * 100).toFixed(0)}%)</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}

function StatCard({ label, value }) {
  return (
    <div style={{ padding: '20px', backgroundColor: '#fff', borderRadius: '8px', boxShadow: '0 1px 3px rgba(0,0,0,0.1)' }}>
      <div style={{ fontSize: '12px', color: '#888', textTransform: 'uppercase' }}>{label}</div>
      <div style={{ fontSize: '28px', fontWeight: 'bold', marginTop: '8px' }}>{value}</div>
    </div>
  );
}

export default Dashboard;