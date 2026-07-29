import React, { useState, useEffect } from 'react';
import { getSummary, getMastery, getStreaks } from '../api';

function Progress() {
  const [summary, setSummary] = useState(null);
  const [mastery, setMastery] = useState(null);
  const [streaks, setStreaks] = useState(null);

  useEffect(() => {
    getSummary().then((res) => setSummary(res.data)).catch(console.error);
    getMastery().then((res) => setMastery(res.data)).catch(console.error);
    getStreaks().then((res) => setStreaks(res.data)).catch(console.error);
  }, []);

  if (!summary) return <div>Loading...</div>;

  return (
    <div>
      <h1>Progress</h1>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '16px', marginTop: '20px' }}>
        <StatCard label="Completion" value={`${summary.completion_percentage}%`} />
        <StatCard label="Avg Mastery" value={`${(summary.average_mastery * 100).toFixed(0)}%`} />
        <StatCard label="Exam Readiness" value={`${(summary.exam_readiness * 100).toFixed(0)}%`} />
        <StatCard label="Current Streak" value={streaks ? `${streaks.current_streak} days` : '—'} />
      </div>

      {mastery?.mastery_distribution && (
        <div style={{ marginTop: '24px' }}>
          <h3>Mastery Distribution</h3>
          {Object.entries(mastery.mastery_distribution).map(([level, count]) => (
            <div key={level} style={{ display: 'flex', alignItems: 'center', marginBottom: '8px' }}>
              <div style={{ width: '120px' }}>{level}</div>
              <div style={{ flex: 1, height: '24px', backgroundColor: '#e0e0e0', borderRadius: '4px', overflow: 'hidden' }}>
                <div style={{
                  width: `${(count / (summary.total_topics_completed || 1)) * 100}%`,
                  height: '100%',
                  backgroundColor: level === 'advanced' ? '#4caf50' : level === 'intermediate' ? '#2196f3' : '#ff9800',
                }} />
              </div>
              <div style={{ marginLeft: '8px', width: '40px' }}>{count}</div>
            </div>
          ))}
        </div>
      )}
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

export default Progress;