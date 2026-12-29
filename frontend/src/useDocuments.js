import { useRef, useState } from 'react'
import { deleteDocument, uploadDocument } from './api/chat'

export default function useDocuments() {
  const [documents, setDocuments] = useState([])
  const [isUploading, setIsUploading] = useState(false)
  const [uploadNotice, setUploadNotice] = useState(null)
  const uploadEpoch = useRef(0)

  // 注销时丢弃仍在网络中的旧账户请求。
  const resetDocuments = () => {
    uploadEpoch.current++
    setIsUploading(false)
    setDocuments([])
    setUploadNotice(null)
  }

  const handleFileChange = async (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return

    setUploadNotice(null)
    const epoch = uploadEpoch.current
    setIsUploading(true)
    try {
      const newDoc = await uploadDocument(file)
      if (epoch !== uploadEpoch.current) return
      setDocuments(prev => [newDoc, ...prev.filter(d => d.id !== newDoc.id)])
      if (newDoc.reused) setUploadNotice({ name: newDoc.filename })
    } catch (err) {
      if (epoch === uploadEpoch.current) setUploadNotice({ error: err.message })
    } finally {
      if (epoch === uploadEpoch.current) setIsUploading(false)
    }
  }

  const handleDeleteDoc = async (docId) => {
    const epoch = uploadEpoch.current
    setUploadNotice(null)
    try {
      await deleteDocument(docId)
      if (epoch !== uploadEpoch.current) return
      setDocuments((prev) => prev.filter((d) => d.id !== docId))
    } catch (err) {
      if (epoch === uploadEpoch.current) setUploadNotice({ error: err.message })
    }
  }

  return { documents, setDocuments, isUploading, uploadNotice, resetDocuments,
    handleFileChange, handleDeleteDoc }
}
