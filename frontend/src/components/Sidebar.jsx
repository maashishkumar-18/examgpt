import React from 'react';
import ExamSwitcher from './ExamSwitcher';

const NAV_ITEMS = [
  { page: 'dashboard', label: '📊 Dashboard', icon: '📊' },
  { page: 'study', label: '📖 Study', icon: '📖' },
  { page: 'progress', label: '📈 Progress', icon: '📈' },
];

function Sidebar({ profile, currentPage, onNavigate, pages, onExamChange }) {
  return (
    <nav style={{
      width: '240px',
      backgroundColor: '#1a1a2e',
      color: '#fff',
      padding: '20px 0',
      display: 'flex',
      flexDirection: 'column',
    }}>
      <div style={{ padding: '0 20px 20px', borderBottom: '1px solid #333' }}>
        <h2 style={{ margin: 0, fontSize: '20px' }}>ExamGPT</h2>
        <p style={{ margin: '8px 0 0', fontSize: '14px', color: '#888' }}>
          {profile?.display_name || 'Student'}
        </p>
      </div>

      <div style={{ paddingTop: '16px', borderBottom: '1px solid #333' }}>
        <ExamSwitcher onExamChange={onExamChange} />
      </div>

      <div style={{ flex: 1, padding: '12px 0' }}>
        {NAV_ITEMS.map((item) => (
          <button
            key={item.page}
            onClick={() => onNavigate(pages[item.page])}
            style={{
              display: 'block',
              width: '100%',
              padding: '12px 20px',
              border: 'none',
              backgroundColor: currentPage === pages[item.page] ? '#16213e' : 'transparent',
              color: currentPage === pages[item.page] ? '#fff' : '#aaa',
              textAlign: 'left',
              cursor: 'pointer',
              fontSize: '14px',
              borderLeft: currentPage === pages[item.page] ? '3px solid #e94560' : '3px solid transparent',
            }}
          >
            {item.label}
          </button>
        ))}
      </div>
    </nav>
  );
}

export default Sidebar;