#include "mp3_reader.hpp"
#include <juce_audio_formats/juce_audio_formats.h>
#include <algorithm>
#include <limits>

#define MINIMP3_FLOAT_OUTPUT
#define MINIMP3_NO_STDIO
#define MINIMP3_ONLY_MP3
#define MINIMP3_IMPLEMENTATION
#include <minimp3_ex.h>

namespace vcpi {
namespace {
class Mp3Reader final : public juce::AudioFormatReader {
public:
    explicit Mp3Reader(std::unique_ptr<juce::InputStream> source)
        : AudioFormatReader(source.get(), "MP3"), io{readSource, input, seekSource, input} {
        source.release(); // AudioFormatReader owns the already-validated stream.
        opened = mp3dec_ex_open_cb(&decoder, &io, MP3D_SEEK_TO_SAMPLE) == 0;
        if (!opened || decoder.info.channels < 1 || decoder.info.channels > 2) return;
        const auto frames = decoder.samples / decoder.info.channels;
        if (frames > std::numeric_limits<juce::int64>::max()) return;
        sampleRate = decoder.info.hz;
        numChannels = decoder.info.channels;
        lengthInSamples = static_cast<juce::int64>(frames);
        bitsPerSample = 32;
        usesFloatingPointData = true;
    }

    ~Mp3Reader() override {
        if (opened) mp3dec_ex_close(&decoder);
    }

    bool readSamples(int* const* dest, int channels, int offset, juce::int64 start, int count) override {
        clearSamplesBeyondAvailableLength(dest, channels, offset, start, count, lengthInSamples);
        if (count <= 0) return true;
        const auto sample = static_cast<std::uint64_t>(start) * numChannels;
        if (decoder.cur_sample != sample && mp3dec_ex_seek(&decoder, sample) != 0) return false;

        mp3dec_frame_info_t info {};
        while (count > 0) {
            float* pcm = nullptr;
            const auto samples = mp3dec_ex_read_frame(&decoder, &pcm, &info,
                                                      static_cast<std::size_t>(count) * numChannels);
            if (samples == 0 || samples % numChannels != 0) return false;
            const auto frames = static_cast<int>(samples / numChannels);
            ReadHelper<juce::AudioData::Float32, juce::AudioData::Float32, juce::AudioData::NativeEndian>
                ::read(dest, offset, channels, pcm, numChannels, frames);
            offset += frames;
            count -= frames;
        }
        return true;
    }

private:
    static std::size_t readSource(void* buffer, std::size_t bytes, void* context) {
        auto& source = *static_cast<juce::InputStream*>(context);
        auto* out = static_cast<char*>(buffer);
        std::size_t total = 0;
        while (total < bytes) {
            const auto count = static_cast<int>(std::min<std::size_t>(bytes - total, std::numeric_limits<int>::max()));
            const int got = source.read(out + total, count);
            if (got <= 0) break;
            total += static_cast<std::size_t>(got);
        }
        return total;
    }

    static int seekSource(std::uint64_t byte, void* context) {
        auto& source = *static_cast<juce::InputStream*>(context);
        return byte <= static_cast<std::uint64_t>(source.getTotalLength()) &&
               source.setPosition(static_cast<juce::int64>(byte)) ? 0 : -1;
    }

    mp3dec_io_t io;
    mp3dec_ex_t decoder {};
    bool opened = false;
};
}

std::unique_ptr<juce::AudioFormatReader> openMp3(std::unique_ptr<juce::InputStream> source) {
    auto reader = std::make_unique<Mp3Reader>(std::move(source));
    if (reader->lengthInSamples <= 0) return nullptr;
    return reader;
}
}
