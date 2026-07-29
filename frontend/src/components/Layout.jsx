import React from 'react';
import Sidebar from './Sidebar';

function Layout({ children, profile, currentPage, onNavigate, pages, onExamChange }) {
  return (
    <div style={{ display: 'flex', minHeight: '100vh' }}>
      <Sidebar
        profile={profile}
        currentPage={currentPage}
        onNavigate={onNavigate}
        pages={pages}
        onExamChange={onExamChange}
      />
      <main style={{ flex: 1, padding: '24px', backgroundColor: '#f5f5f5' }}>
        {children}
      </main>
    </div>
  );
}

export default Layout;