'use client';

import { useState, useEffect } from 'react';
import axios from 'axios';
import { Upload, Settings, MessageSquare, FileAudio, Trash2, Play, RefreshCw } from 'lucide-react';

interface ProcessedFile {
  id: string;
  originalName: string;
  status: 'uploading' | 'processing' | 'done' | 'error';
  wavFilename?: string;
  progress: number;
  error?: string;
  originalFile?: File;
  // New fields for progress tracking
  stageName?: string;
  elapsedSeconds?: number;
  estimatedSeconds?: number;
  startedAt?: string;
  wordCount?: number;
  transcriptText?: string; // Transkript natijasi
}

interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

export default function Home() {
  const [backendUrl, setBackendUrl] = useState('http://127.0.0.1:8000');
  const [files, setFiles] = useState<ProcessedFile[]>([]);
  const [selectedFile, setSelectedFile] = useState<ProcessedFile | null>(null);
  const [chatHistory, setChatHistory] = useState<ChatMessage[]>([]);
  const [chatHistories, setChatHistories] = useState<Record<string, ChatMessage[]>>({}); // Har bir fayl uchun alohida history
  const [chatInput, setChatInput] = useState('');
  const [isChatLoading, setIsChatLoading] = useState(false);
  const [showTranscript, setShowTranscript] = useState(true); // Default true - har doim ko'rsatsin

  // Helper function to format seconds into human-readable time
  const formatTime = (seconds: number | undefined): string => {
    if (seconds === undefined || seconds === null) return '--:--';
    if (seconds < 60) return `${seconds}s`;
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    if (mins < 60) return `${mins}m ${secs}s`;
    const hours = Math.floor(mins / 60);
    const remainingMins = mins % 60;
    return `${hours}h ${remainingMins}m`;
  };

  // Load saved data from localStorage on mount
  useEffect(() => {
    const savedUrl = localStorage.getItem('backendUrl');
    if (savedUrl) setBackendUrl(savedUrl);
    
    // Load saved files
    const savedFiles = localStorage.getItem('processedFiles');
    if (savedFiles) {
      try {
        const parsed = JSON.parse(savedFiles);
        // originalFile ni tiklash mumkin emas, shuning uchun undefined qilamiz
        setFiles(parsed.map((f: ProcessedFile) => ({ ...f, originalFile: undefined })));
      } catch (e) {
        console.error('Failed to load saved files', e);
      }
    }
    
    // Load saved chat histories
    const savedHistories = localStorage.getItem('chatHistories');
    if (savedHistories) {
      try {
        setChatHistories(JSON.parse(savedHistories));
      } catch (e) {
        console.error('Failed to load chat histories', e);
      }
    }
  }, []);

  // Save files to localStorage when changed
  useEffect(() => {
    if (files.length > 0) {
      // originalFile ni saqlamaymiz (File object serialize qilib bo'lmaydi)
      const toSave = files.map(f => ({ ...f, originalFile: undefined }));
      localStorage.setItem('processedFiles', JSON.stringify(toSave));
    }
  }, [files]);

  // Save chat histories to localStorage when changed
  useEffect(() => {
    if (Object.keys(chatHistories).length > 0) {
      localStorage.setItem('chatHistories', JSON.stringify(chatHistories));
    }
  }, [chatHistories]);

  // Load chat history for selected file
  useEffect(() => {
    if (selectedFile?.wavFilename) {
      const history = chatHistories[selectedFile.wavFilename] || [];
      setChatHistory(history);
    } else {
      setChatHistory([]);
    }
  }, [selectedFile, chatHistories]);

  const handleUrlChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setBackendUrl(e.target.value);
    localStorage.setItem('backendUrl', e.target.value);
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files || e.target.files.length === 0) return;

    const file = e.target.files[0];
    const fileId = Math.random().toString(36).substring(7);
    
    const newFile: ProcessedFile = {
      id: fileId,
      originalName: file.name,
      status: 'uploading',
      progress: 0
      ,originalFile: file
    };

    setFiles(prev => [newFile, ...prev]);

    const formData = new FormData();
    formData.append('file', file);

    try {
      const response = await axios.post(`${backendUrl}/upload/`, formData, {
        headers: {
          'Content-Type': 'multipart/form-data',
        },
        onUploadProgress: (progressEvent) => {
          const percentCompleted = Math.round((progressEvent.loaded * 100) / (progressEvent.total || 1));
          setFiles(prev => prev.map(f => 
            f.id === fileId ? { ...f, progress: percentCompleted } : f
          ));
        }
      });

      // Backend may return different keys for the output filename. Support multiple possibilities.
      const wavFilename = response.data.filename || response.data.output || response.data.output_filename || response.data.file;
      if (!wavFilename) {
        console.error('Upload response missing wav filename', response.data);
        setFiles(prev => prev.map(f => f.id === fileId ? { ...f, status: 'error', error: 'No filename in upload response' } : f));
        return;
      }

      setFiles(prev => prev.map(f => 
        f.id === fileId ? { ...f, status: 'processing', wavFilename, progress: 100 } : f
      ));

      // Start polling for status
      pollStatus(fileId, wavFilename);

    } catch (error) {
      console.error(error);
      setFiles(prev => prev.map(f => 
        f.id === fileId ? { ...f, status: 'error', error: 'Upload failed' } : f
      ));
    }
  };

  // Retry / reupload handler using stored originalFile
  const retryUpload = async (fileId: string) => {
    const target = files.find(f => f.id === fileId);
    if (!target) return;
    if (!target.originalFile) {
      // nothing to retry
      setFiles(prev => prev.map(f => f.id === fileId ? { ...f, error: 'Original file missing' } : f));
      return;
    }

    // Set status to uploading
    setFiles(prev => prev.map(f => f.id === fileId ? { ...f, status: 'uploading', progress: 0, error: undefined } : f));

    const formData = new FormData();
    formData.append('file', target.originalFile as Blob);
    // Tell backend to force reprocess if it detects a duplicate marker
    formData.append('force', 'true');

    try {
      const response = await axios.post(`${backendUrl}/upload/`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
        onUploadProgress: (progressEvent) => {
          const percentCompleted = Math.round((progressEvent.loaded * 100) / (progressEvent.total || 1));
          setFiles(prev => prev.map(f => f.id === fileId ? { ...f, progress: percentCompleted } : f));
        }
      });

      const wavFilename = response.data.filename || response.data.output || response.data.output_filename || response.data.file;
      if (!wavFilename) {
        console.error('Retry upload response missing wav filename', response.data);
        setFiles(prev => prev.map(f => f.id === fileId ? { ...f, status: 'error', error: 'No filename in retry response' } : f));
        return;
      }
      setFiles(prev => prev.map(f => f.id === fileId ? { ...f, status: 'processing', wavFilename, progress: 100 } : f));
      pollStatus(fileId, wavFilename);
    } catch (err) {
      console.error('Retry upload failed', err);
      setFiles(prev => prev.map(f => f.id === fileId ? { ...f, status: 'error', error: 'Retry failed' } : f));
    }
  };

  const pollStatus = async (fileId: string, wavFilename: string) => {
    const interval = setInterval(async () => {
      try {
        const res = await axios.get(`${backendUrl}/transcription/${wavFilename}`);
        const data = res.data;
        const status = data.status; // 'done', 'processing', 'error'

        if (status === 'done') {
          setFiles(prev => prev.map(f => 
            f.id === fileId ? { 
              ...f, 
              status: 'done',
              stageName: data.stage_name || 'Tayyor',
              elapsedSeconds: data.elapsed_seconds,
              wordCount: data.word_count,
              progress: 100,
              transcriptText: data.text || '' // Transkript matnini saqlash
            } : f
          ));
          clearInterval(interval);
        } else if (status === 'error') {
          setFiles(prev => prev.map(f => 
            f.id === fileId ? { 
              ...f, 
              status: 'error', 
              error: data.error,
              stageName: data.stage_name || 'Xatolik'
            } : f
          ));
          clearInterval(interval);
        } else if (status === 'processing') {
          // Update progress info while processing
          setFiles(prev => prev.map(f => 
            f.id === fileId ? { 
              ...f, 
              stageName: data.stage_name || 'Ishlanmoqda...',
              progress: data.progress || f.progress,
              elapsedSeconds: data.elapsed_seconds,
              estimatedSeconds: data.estimated_seconds,
              startedAt: data.started_at
            } : f
          ));
        }
      } catch (e) {
        console.error("Polling error", e);
      }
    }, 1500); // Poll every 1.5 seconds for smoother updates
  };

  const handleChatSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!chatInput.trim() || !selectedFile || !selectedFile.wavFilename) return;

    const userMessage = chatInput;
    const wavFilename = selectedFile.wavFilename;
    setChatInput('');
    
    // Add user message to both local state and persistent storage
    const newUserMsg: ChatMessage = { role: 'user', content: userMessage };
    setChatHistory(prev => [...prev, newUserMsg]);
    setChatHistories(prev => ({
      ...prev,
      [wavFilename]: [...(prev[wavFilename] || []), newUserMsg]
    }));
    
    setIsChatLoading(true);

    try {
      const res = await axios.post(`${backendUrl}/chat`, {
        filename: wavFilename,
        query: userMessage,
        model: "llama3.1:8b"
      });

      const assistantMsg: ChatMessage = { role: 'assistant', content: res.data.response };
      setChatHistory(prev => [...prev, assistantMsg]);
      setChatHistories(prev => ({
        ...prev,
        [wavFilename]: [...(prev[wavFilename] || []), assistantMsg]
      }));
    } catch (error: any) {
      const errorMsg: ChatMessage = { role: 'assistant', content: `Error: ${error.message}` };
      setChatHistory(prev => [...prev, errorMsg]);
      setChatHistories(prev => ({
        ...prev,
        [wavFilename]: [...(prev[wavFilename] || []), errorMsg]
      }));
    } finally {
      setIsChatLoading(false);
    }
  };

  // Clear chat history for current file
  const clearChatHistory = () => {
    if (selectedFile?.wavFilename) {
      setChatHistory([]);
      setChatHistories(prev => {
        const updated = { ...prev };
        delete updated[selectedFile.wavFilename!];
        return updated;
      });
    }
  };

  return (
    <main className="min-h-screen bg-gray-900 text-gray-100 p-8">
      <div className="max-w-6xl mx-auto">
        <header className="flex justify-between items-center mb-8">
          <h1 className="text-3xl font-bold text-indigo-400">Sinxron Tarjima & Chat</h1>
          <div className="flex items-center gap-2 bg-gray-800 p-2 rounded-lg">
            <Settings size={20} className="text-gray-400" />
            <input 
              type="text" 
              value={backendUrl} 
              onChange={handleUrlChange}
              className="bg-transparent border-none focus:ring-0 text-sm w-64 text-gray-300"
              placeholder="Backend URL (e.g. http://localhost:8000)"
            />
          </div>
        </header>

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
          {/* Left Column: Upload & Files */}
          <div className="lg:col-span-1 space-y-6">
            {/* Upload Area */}
            <div className="bg-gray-800 p-6 rounded-xl border-2 border-dashed border-gray-700 hover:border-indigo-500 transition-colors">
              <label className="flex flex-col items-center cursor-pointer">
                <Upload size={48} className="text-indigo-500 mb-4" />
                <span className="text-lg font-medium">Video yoki Audio yuklash</span>
                <span className="text-sm text-gray-500 mt-2">MP4, MP3, WAV (Max 100MB)</span>
                <input type="file" className="hidden" onChange={handleFileUpload} accept="audio/*,video/*" />
              </label>
            </div>

            {/* File List */}
            <div className="space-y-4">
              <h2 className="text-xl font-semibold mb-4">Fayllar</h2>
              {files.map(file => (
                <div 
                  key={file.id} 
                  onClick={() => file.status === 'done' && setSelectedFile(file)}
                  className={`bg-gray-800 p-4 rounded-lg cursor-pointer transition-all ${selectedFile?.id === file.id ? 'ring-2 ring-indigo-500' : 'hover:bg-gray-750'}`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <div className="flex items-center gap-3 overflow-hidden">
                      <FileAudio className="text-indigo-400 flex-shrink-0" />
                      <span className="truncate font-medium">{file.originalName}</span>
                    </div>
                    {file.status === 'uploading' && <span className="text-xs text-blue-400">{file.progress}%</span>}
                    {file.status === 'processing' && <RefreshCw className="animate-spin text-yellow-500" size={16} />}
                    {file.status === 'done' && <Play className="text-green-500" size={16} />}
                    {file.status === 'error' && (
                      <div className="flex items-center gap-2">
                        <span className="text-red-500 text-xs">Error</span>
                        <button onClick={(e) => { e.stopPropagation(); retryUpload(file.id); }} className="text-sm text-indigo-300 hover:text-indigo-100 px-2 py-1 rounded bg-gray-700/40">
                          Retry
                        </button>
                      </div>
                    )}
                  </div>
                  
                  {/* Progress bar for uploading */}
                  {file.status === 'uploading' && (
                    <div className="w-full bg-gray-700 rounded-full h-2">
                      <div className="bg-indigo-500 h-2 rounded-full transition-all" style={{ width: `${file.progress}%` }}></div>
                    </div>
                  )}

                  {/* Processing status with stage name and time */}
                  {file.status === 'processing' && (
                    <div className="mt-2 space-y-2">
                      <div className="w-full bg-gray-700 rounded-full h-2">
                        <div className="bg-yellow-500 h-2 rounded-full transition-all animate-pulse" style={{ width: `${file.progress || 30}%` }}></div>
                      </div>
                      <div className="flex justify-between items-center text-xs">
                        <span className="text-yellow-400">{file.stageName || 'Ishlanmoqda...'}</span>
                        <span className="text-gray-400">
                          ⏱ {formatTime(file.elapsedSeconds)}
                          {file.estimatedSeconds && ` / ~${formatTime(file.estimatedSeconds)}`}
                        </span>
                      </div>
                    </div>
                  )}

                  {/* Done status with completion info */}
                  {file.status === 'done' && (
                    <div className="mt-2 flex justify-between items-center text-xs text-gray-400">
                      <span className="text-green-400">✓ {file.stageName || 'Tayyor'}</span>
                      <span>
                        {file.wordCount && `${file.wordCount} so'z • `}
                        {file.elapsedSeconds && `${formatTime(file.elapsedSeconds)}`}
                      </span>
                    </div>
                  )}

                  {/* Error status */}
                  {file.status === 'error' && file.error && (
                    <div className="mt-2 text-xs text-red-400 truncate">
                      {file.error}
                    </div>
                  )}
                </div>
              ))}
              {files.length === 0 && (
                <p className="text-gray-500 text-center py-4">Hozircha fayllar yo'q</p>
              )}
            </div>
          </div>

          {/* Right Column: Chat Interface */}
          <div className="lg:col-span-2 bg-gray-800 rounded-xl flex flex-col h-[600px]">
            {selectedFile ? (
              <>
                <div className="p-4 border-b border-gray-700 flex justify-between items-center">
                  <h3 className="font-semibold flex items-center gap-2">
                    <MessageSquare size={20} className="text-indigo-400" />
                    Chat: {selectedFile.originalName}
                  </h3>
                  <div className="flex items-center gap-2">
                    <button 
                      onClick={() => setShowTranscript(!showTranscript)} 
                      className={`text-xs px-3 py-1 rounded ${showTranscript ? 'bg-indigo-600 text-white' : 'bg-gray-700 text-gray-300 hover:bg-gray-600'}`}
                    >
                      📝 Transkript
                    </button>
                    <button onClick={clearChatHistory} className="text-xs text-gray-400 hover:text-white flex items-center gap-1">
                      <Trash2 size={14} /> Tozalash
                    </button>
                  </div>
                </div>

                {/* Transcript Panel */}
                {showTranscript && selectedFile.transcriptText && (
                  <div className="p-4 border-b border-gray-700 bg-gray-900/50 max-h-48 overflow-y-auto">
                    <div className="flex justify-between items-center mb-2">
                      <span className="text-xs text-gray-400 font-medium">📄 Transkript natijasi ({selectedFile.wordCount} so'z)</span>
                      <button 
                        onClick={() => navigator.clipboard.writeText(selectedFile.transcriptText || '')}
                        className="text-xs text-indigo-400 hover:text-indigo-300"
                      >
                        📋 Nusxalash
                      </button>
                    </div>
                    <p className="text-sm text-gray-300 whitespace-pre-wrap leading-relaxed">
                      {selectedFile.transcriptText}
                    </p>
                  </div>
                )}

                <div className="flex-1 overflow-y-auto p-4 space-y-4">
                  {chatHistory.length === 0 && (
                    <div className="text-center text-gray-500 mt-20">
                      <p>Ushbu fayl bo'yicha savol bering.</p>
                      <p className="text-xs mt-2">Transkript LLM ga avtomatik yuboriladi</p>
                    </div>
                  )}
                  {chatHistory.map((msg, idx) => (
                    <div key={idx} className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                      <div className={`max-w-[80%] p-3 rounded-lg ${msg.role === 'user' ? 'bg-indigo-600 text-white' : 'bg-gray-700 text-gray-200'}`}>
                        {msg.content}
                      </div>
                    </div>
                  ))}
                  {isChatLoading && (
                    <div className="flex justify-start">
                      <div className="bg-gray-700 p-3 rounded-lg animate-pulse">
                        ...
                      </div>
                    </div>
                  )}
                </div>

                <form onSubmit={handleChatSubmit} className="p-4 border-t border-gray-700 flex gap-2">
                  <input 
                    type="text" 
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    placeholder="Savolingizni yozing..."
                    className="flex-1 bg-gray-900 border border-gray-600 rounded-lg px-4 py-2 focus:outline-none focus:border-indigo-500"
                  />
                  <button 
                    type="submit" 
                    disabled={isChatLoading}
                    className="bg-indigo-600 hover:bg-indigo-700 text-white px-6 py-2 rounded-lg disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    Yuborish
                  </button>
                </form>
              </>
            ) : (
              <div className="flex flex-col items-center justify-center h-full text-gray-500">
                <MessageSquare size={48} className="mb-4 opacity-50" />
                <p>Chatni boshlash uchun fayl tanlang</p>
              </div>
            )}
          </div>
        </div>
      </div>
    </main>
  );
}
